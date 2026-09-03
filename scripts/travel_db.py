#!/usr/bin/env python3
"""
Travel Planner Database Manager

Manages user travel preferences, past trips, and current trip plans.

数据层三条硬保证（tests/test_travel_db.py 有回归断言，不得退化）：

- **原子写**：先 `json.dumps` 完成序列化，再写到同目录的 `<file>.tmp-<pid>-<rand>`，
  最后 `os.replace` 覆盖。序列化失败（如值里混进 datetime）或写到一半崩溃都不会碰
  原文件——历史 bug：`json.dump` 直接流进已截断的文件，异常后留下半截 JSON，下一次
  读取被当成 `{}`，再写入时用只含新记录的对象覆盖，**历史行程静默丢失**。禁止复现。
- **坏文件不吞**：JSON 解析失败 / 顶层不是对象时，把原文件改名为
  `<file>.corrupt-<UTC 时间>` 原样保留，并抛 `TravelDbCorruptError`（ValueError 子类，
  信息里写明两个路径），绝不返回 `{}` 让后续写入覆盖它。文件不存在仍返回 `{}`。
- **读改写加锁**：所有 read-modify-write 走 `<数据目录>/.lock` 上的跨进程排他锁
  （POSIX `fcntl.flock` / Windows `msvcrt.locking`，二者皆无则退化为不加锁），
  两个会话共用同一数据目录时不会互相覆盖。锁可重入。

权限：只对**本脚本自己创建**的目录 chmod 0700、自己写出的文件 0600。预先存在的目录
（例如把 TRAVEL_PLANNER_HOME 指到 agent 工作区）保持原有权限一字不动。
所有文本文件读写显式使用 UTF-8，JSON 落盘 `ensure_ascii=False`（中文可直接读）。
"""

import json
import os
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, NoReturn, Optional, Set, Tuple

try:  # POSIX 文件锁
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
try:  # Windows 文件锁
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]

# 数据目录解析（跨平台可移植，不绑定任何 agent 运行时）：
#   1. 环境变量 TRAVEL_PLANNER_HOME（宿主可显式指定）
#   2. 缺省 ~/.travel_planner（不绑 .claude 等特定运行时目录）
DB_DIR = Path(
    os.environ.get("TRAVEL_PLANNER_HOME")
    or (Path.home() / ".travel_planner")
)
PREFERENCES_FILE = DB_DIR / "preferences.json"
TRIPS_FILE = DB_DIR / "trips.json"
LOCK_FILE = DB_DIR / ".lock"

# Windows msvcrt 路径的等锁上限（秒）；POSIX flock 为阻塞等待。
LOCK_TIMEOUT_SECONDS = 60


class TravelDbCorruptError(ValueError):
    """数据文件不是合法的 JSON 对象。

    原文件已改名为 `<file>.corrupt-<UTC 时间>` 原样保留（路径见异常信息），
    未被覆盖或删除；下一次读写会以空数据重建该文件。
    """


# ============================================================================
# 底层：权限 / 目录 / 锁 / 原子写 / 坏文件隔离
# ============================================================================

def _lock_down(path: Path, mode: int) -> None:
    """收紧权限：偏好/行程含个人信息，仅本人可读写（目录 0700 / 文件 0600）。
    显式 chmod 而非依赖 mkdir(mode=)，避免 umask 影响。best-effort（非 POSIX 环境静默跳过）。
    只允许对本脚本自己创建的路径调用——预先存在的目录不得收紧（见 _mkdir_private）。"""
    try:
        os.chmod(path, mode)
    except (OSError, NotImplementedError):
        pass


def _mkdir_private(path: Path) -> bool:
    """确保数据目录存在。返回是否由本次调用创建。

    只有本函数真正创建出来的目录才 chmod 0700；预先存在的目录（如共享工作区）
    保持原权限。与别的进程竞争创建时对方先建成 → 视为"不是我们创建的"，同样不动。
    """
    if path.is_dir():
        return False
    if path.exists():
        raise NotADirectoryError(f"TRAVEL_PLANNER_HOME 指向的不是目录: {path}")
    try:
        path.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        return False
    _lock_down(path, 0o700)
    return True


_thread_lock = threading.RLock()
_lock_depth = 0


def _acquire_file_lock(fd: int) -> bool:
    """阻塞获取排他锁。返回是否真正持有锁（文件系统不支持 flock 时降级为 False 并继续）。"""
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return True
        except OSError as e:  # 例如部分 NFS 挂载不支持 flock
            print(f"warning: 文件锁不可用（{e}），本次操作不加锁", file=sys.stderr)
            return False
    if msvcrt is not None:
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)  # 内部每秒重试、约 10 次后抛 OSError
                return True
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"等待数据目录锁超时（{LOCK_TIMEOUT_SECONDS}s）: {LOCK_FILE}")
    return False


def _release_file_lock(fd: int) -> None:
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        elif msvcrt is not None:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


@contextmanager
def _locked() -> Iterator[None]:
    """跨进程排他锁（可重入），包住每一段 read-modify-write。

    锁文件 `<数据目录>/.lock`；同一进程内嵌套进入只计数不重复加锁
    （flock 对同一进程的第二个 fd 也会阻塞，不可重入会死锁）。
    """
    global _lock_depth
    with _thread_lock:
        if _lock_depth > 0:
            _lock_depth += 1
            try:
                yield
            finally:
                _lock_depth -= 1
            return
        _mkdir_private(DB_DIR)
        fd = os.open(str(LOCK_FILE), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            held = _acquire_file_lock(fd)
            _lock_depth = 1
            try:
                yield
            finally:
                _lock_depth = 0
                if held:
                    _release_file_lock(fd)
        finally:
            os.close(fd)


def _write_json_atomic(file_path: Path, data: Dict[str, Any]) -> None:
    """先序列化、再写临时文件、最后 os.replace。任何一步失败原文件字节不变。"""
    # 序列化失败（TypeError 等）在这里抛出——此时还没碰任何文件
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = file_path.with_name(
        f"{file_path.name}.tmp-{os.getpid()}-{secrets.token_hex(4)}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        _lock_down(tmp, 0o600)  # 临时文件是我们创建的：无论 umask 都收到 0600
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp), str(file_path))
    except BaseException:
        try:
            os.unlink(str(tmp))
        except OSError:
            pass
        raise


def _parse_json_object(raw: bytes) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """返回 (data, None)，或解析失败时 (None, 原因)。"""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except UnicodeDecodeError as e:
        return None, f"不是 UTF-8 文本（{e}）"
    except json.JSONDecodeError as e:
        return None, f"不是合法 JSON（{e}）"
    if not isinstance(data, dict):
        return None, f"顶层应是 JSON 对象，实际是 {type(data).__name__}"
    return data, None


def _quarantine(file_path: Path) -> Path:
    """把坏文件改名为 <file>.corrupt-<UTC 时间> 原样保留，返回新路径。"""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = file_path.with_name(f"{file_path.name}.corrupt-{stamp}")
    n = 1
    while target.exists():
        n += 1
        target = file_path.with_name(f"{file_path.name}.corrupt-{stamp}-{n}")
    os.replace(str(file_path), str(target))
    return target


# ============================================================================
# 文件级读写
# ============================================================================

def _default_preferences() -> Dict[str, Any]:
    return {
        "initialized": False,
        "created_at": datetime.now().isoformat(),
        "travel_style": "",
        "budget_level": "",
        "accommodation_preference": [],
        "interests": [],
        "dietary_restrictions": [],
        "accessibility_needs": [],
        "preferred_activities": [],
        "pace_preference": "",
        "travel_companions": "",
        "language_skills": [],
        "previous_destinations": [],
        "bucket_list": []
    }


def _default_trips() -> Dict[str, Any]:
    return {
        "current_trips": [],
        "upcoming_trips": [],
        "past_trips": [],
        "trip_ideas": []
    }


def ensure_db_files() -> None:
    """Ensure the data dir and both JSON files exist（缺省内容原子写入、加锁防双建）."""
    _mkdir_private(DB_DIR)
    if PREFERENCES_FILE.exists() and TRIPS_FILE.exists():
        return
    with _locked():
        if not PREFERENCES_FILE.exists():
            _write_json_atomic(PREFERENCES_FILE, _default_preferences())
        if not TRIPS_FILE.exists():
            _write_json_atomic(TRIPS_FILE, _default_trips())


def load_json(file_path: Path) -> Dict[str, Any]:
    """Load a JSON object from file.

    文件不存在 → {}。内容损坏（非法 JSON / 顶层不是对象）→ 把原文件改名
    `<file>.corrupt-<UTC 时间>` 保留并抛 TravelDbCorruptError，绝不返回 {} 吞掉。
    """
    ensure_db_files()
    try:
        raw = file_path.read_bytes()
    except FileNotFoundError:
        return {}
    data, reason = _parse_json_object(raw)
    if reason is None:
        return data  # type: ignore[return-value]

    # 坏文件：加锁后确认内容没被别的进程修好/隔离，再动手改名
    with _locked():
        try:
            current = file_path.read_bytes()
        except FileNotFoundError:
            return {}  # 已被另一进程隔离；下一次 ensure_db_files 会重建
        if current != raw:
            data, reason = _parse_json_object(current)
            if reason is None:
                return data  # type: ignore[return-value]
            raw = current
        moved = _quarantine(file_path)

    raise TravelDbCorruptError(
        f"数据文件损坏：{file_path}（{reason}）。"
        f"原文件已原样改名保留为 {moved}（未覆盖、未删除，数据仍在）；"
        f"请人工修复后改回 {file_path.name}，或从中恢复需要的记录。"
        f"下一次读写会以空数据重建 {file_path.name}。")


def save_json(file_path: Path, data: Dict[str, Any]) -> None:
    """Save JSON to file（原子写，见 _write_json_atomic）。"""
    ensure_db_files()
    _write_json_atomic(file_path, data)


def _now_iso() -> str:
    return datetime.now().isoformat()


# ============================================================================
# PREFERENCES MANAGEMENT
# ============================================================================

def is_initialized() -> bool:
    """Check if travel preferences are initialized."""
    prefs = load_json(PREFERENCES_FILE)
    return prefs.get("initialized", False)


def get_preferences() -> Dict[str, Any]:
    """Get user travel preferences."""
    return load_json(PREFERENCES_FILE)


def save_preferences(preferences: Dict[str, Any]) -> None:
    """Save user travel preferences（合并进已有偏好，并置 initialized=True）."""
    if not isinstance(preferences, dict):
        raise TypeError(f"preferences 必须是 dict（JSON 对象），实际是 {type(preferences).__name__}")
    with _locked():
        prefs = load_json(PREFERENCES_FILE)
        prefs.update(preferences)
        prefs["initialized"] = True
        prefs["last_updated"] = _now_iso()
        save_json(PREFERENCES_FILE, prefs)


def update_preference(key: str, value: Any) -> None:
    """Update a specific preference."""
    with _locked():
        prefs = load_json(PREFERENCES_FILE)
        prefs[key] = value
        prefs["last_updated"] = _now_iso()
        save_json(PREFERENCES_FILE, prefs)


def add_to_bucket_list(destination: str, notes: str = "") -> None:
    """Add destination to bucket list."""
    with _locked():
        prefs = load_json(PREFERENCES_FILE)
        if not isinstance(prefs.get("bucket_list"), list):
            prefs["bucket_list"] = []
        prefs["bucket_list"].append({
            "destination": destination,
            "notes": notes,
            "added_at": _now_iso()
        })
        save_json(PREFERENCES_FILE, prefs)


# ============================================================================
# TRIP MANAGEMENT
# ============================================================================

# 行程生命周期四态。key = add_trip 的 status，value = trips.json 里的列表名。
TRIP_STATUS_KEYS = {
    "idea": "trip_ideas",
    "upcoming": "upcoming_trips",
    "current": "current_trips",
    "past": "past_trips",
}

# get_trips 的查询别名：四态 + "ideas"（历史写法）+ "all"
TRIP_QUERY_KEYS = dict(TRIP_STATUS_KEYS, ideas="trip_ideas")


def _iter_trip_lists(trips: Dict[str, Any]):
    """遍历所有状态的行程列表（旧数据文件可能缺某个 key，用 get 兼容）。"""
    for key in ("current_trips", "upcoming_trips", "past_trips", "trip_ideas"):
        lst = trips.get(key, [])
        yield lst if isinstance(lst, list) else []


def _existing_ids(trips: Dict[str, Any]) -> Set[str]:
    return {str(t.get("id")) for lst in _iter_trip_lists(trips)
            for t in lst if isinstance(t, dict)}


def _new_id(existing: Set[str]) -> str:
    """ID 一律为字符串（时间戳）；极端情况下同一微秒重复则加后缀保证唯一。"""
    base = str(datetime.now().timestamp())
    trip_id = base
    bump = 0
    while trip_id in existing:
        bump += 1
        trip_id = f"{base}-{bump}"
    return trip_id


def get_trips(status: str = "all") -> Dict[str, List[Dict]]:
    """
    Get trips by status.

    Args:
        status: "current", "upcoming", "past", "ideas"（或 "idea"）, or "all"

    未知 status → ValueError（不再静默返回 {}，与 add_trip 一致）。
    """
    if status != "all" and status not in TRIP_QUERY_KEYS:
        raise ValueError(
            f"未知行程状态: {status!r}，可选：{sorted(TRIP_QUERY_KEYS)} 或 'all'。")
    trips = load_json(TRIPS_FILE)
    if status == "all":
        return trips
    key = TRIP_QUERY_KEYS[status]
    return {key: trips.get(key, [])}


def add_trip(trip: Dict[str, Any], status: str = "current") -> str:
    """
    Add a new trip.

    Args:
        trip: Trip data（不会被修改——内部浅拷贝后再加 id/created_at）
        status: "idea" / "upcoming" / "current" / "past"

    Returns:
        Trip ID（字符串）

    未知 status 直接 ValueError——历史 bug：曾静默忽略未知状态，返回"成功"的
    trip_id 但数据根本没落盘（upcoming 假保存）。禁止复现。
    值不可 JSON 序列化（如 datetime）→ TypeError，且 trips.json 字节不变。
    """
    if status not in TRIP_STATUS_KEYS:
        raise ValueError(
            f"未知行程状态: {status!r}，可选：{sorted(TRIP_STATUS_KEYS)}。"
            "不做静默忽略——否则会返回 ID 但数据不落盘。")
    if not isinstance(trip, dict):
        raise TypeError(f"trip 必须是 dict（JSON 对象），实际是 {type(trip).__name__}")

    record = dict(trip)  # 不改调用方的 dict
    with _locked():
        trips = load_json(TRIPS_FILE)
        trip_id = _new_id(_existing_ids(trips))
        record["id"] = trip_id
        record["created_at"] = _now_iso()
        trips.setdefault(TRIP_STATUS_KEYS[status], []).append(record)
        save_json(TRIPS_FILE, trips)
    return trip_id


def update_trip(trip_id: str, updates: Dict[str, Any]) -> bool:
    """Update a trip.

    注意：`locked` 字段不接受经由本函数修改——锁定/解锁只能走
    lock_item() / unlock_item()，防止批量更新静默冲掉用户已确认的安排。
    """
    updates = {k: v for k, v in updates.items() if k != "locked"}
    with _locked():
        trips = load_json(TRIPS_FILE)
        for trip_list in _iter_trip_lists(trips):
            for trip in trip_list:
                if trip.get("id") == trip_id:
                    trip.update(updates)
                    trip["updated_at"] = _now_iso()
                    save_json(TRIPS_FILE, trips)
                    return True
    return False


def get_trip_by_id(trip_id: str) -> Optional[Dict[str, Any]]:
    """Get a specific trip by ID."""
    trips = load_json(TRIPS_FILE)

    for trip_list in _iter_trip_lists(trips):
        for trip in trip_list:
            if trip.get("id") == trip_id:
                return trip
    return None


# ============================================================================
# ITINERARY MANAGEMENT
# ============================================================================

def add_itinerary_item(trip_id: str, item: Dict[str, Any]) -> bool:
    """Add an item to trip itinerary（current 与 upcoming 均可——出发前排程是常态）.

    item 不会被修改（内部拷贝后再加 id，id 为字符串）。
    """
    if not isinstance(item, dict):
        raise TypeError(f"item 必须是 dict（JSON 对象），实际是 {type(item).__name__}")
    record = dict(item)
    with _locked():
        trips = load_json(TRIPS_FILE)
        for trip in [*trips.get("current_trips", []), *trips.get("upcoming_trips", [])]:
            if trip.get("id") == trip_id:
                if not isinstance(trip.get("itinerary"), list):
                    trip["itinerary"] = []

                record["id"] = str(datetime.now().timestamp())
                trip["itinerary"].append(record)

                # Sort by date
                trip["itinerary"].sort(key=lambda x: str(x.get("date", "")))

                save_json(TRIPS_FILE, trips)
                return True
    return False


def get_itinerary(trip_id: str) -> List[Dict[str, Any]]:
    """Get trip itinerary."""
    trip = get_trip_by_id(trip_id)
    if trip:
        return trip.get("itinerary", [])
    return []


# ============================================================================
# LOCKED ITEMS（修改闭环：已确认项锁定）
# ============================================================================

def lock_item(trip_id: str, item: str) -> bool:
    """锁定一条已确认的安排（如 "10/2 DPS→LBJ 航班已出票"）。

    锁定项 = 硬约束：后续任何重排/局部修改都不得改动它（SKILL.md 规则 10），
    只能通过 unlock_item() 显式解锁。update_trip() 在数据层拒绝覆盖 locked。
    """
    if not item or not str(item).strip():
        return False
    with _locked():
        trips = load_json(TRIPS_FILE)
        for trip_list in _iter_trip_lists(trips):
            for trip in trip_list:
                if trip.get("id") == trip_id:
                    locked = trip.get("locked")
                    if not isinstance(locked, list):
                        locked = trip["locked"] = []
                    locked.append({
                        "item": str(item).strip(),
                        "locked_at": _now_iso()
                    })
                    save_json(TRIPS_FILE, trips)
                    return True
    return False


def unlock_item(trip_id: str, index: int) -> bool:
    """按序号解锁（序号从 0 起，见 get_locked() / CLI `locked` 输出）。"""
    with _locked():
        trips = load_json(TRIPS_FILE)
        for trip_list in _iter_trip_lists(trips):
            for trip in trip_list:
                if trip.get("id") == trip_id:
                    locked = trip.get("locked", [])
                    if isinstance(locked, list) and 0 <= index < len(locked):
                        locked.pop(index)
                        save_json(TRIPS_FILE, trips)
                        return True
                    return False
    return False


def get_locked(trip_id: str) -> List[Dict[str, Any]]:
    """读取某行程的全部锁定项。修改行程前必读（SKILL.md 规则 10）。"""
    trip = get_trip_by_id(trip_id)
    return trip.get("locked", []) if trip else []


# ============================================================================
# UTILITY FUNCTIONS
# ============================================================================

def reset_all() -> None:
    """Reset all data (use with caution). `.corrupt-*` 备份不动。"""
    with _locked():
        for file_path in [PREFERENCES_FILE, TRIPS_FILE]:
            if file_path.exists():
                file_path.unlink()
        ensure_db_files()


# ============================================================================
# CLI INTERFACE
# ============================================================================

USAGE = """Travel Planner Database Manager

Usage:
  python3 travel_db.py is_initialized
  python3 travel_db.py get_preferences
  python3 travel_db.py get_trips [current|upcoming|past|ideas|all]
  python3 travel_db.py save_preferences [--file F]
      从 F（或 stdin）读一个 JSON 对象并合并进偏好，输出 "saved <n> keys"
  python3 travel_db.py add_trip [--file F] [--status idea|upcoming|current|past]
      从 F（或 stdin）读行程 JSON 对象，输出新 trip_id（缺省 status=current）
  python3 travel_db.py locked <trip_id>
  python3 travel_db.py lock <trip_id> "<已确认安排>"
  python3 travel_db.py unlock <trip_id> <序号>
  python3 travel_db.py reset [--yes]
      清空全部偏好与行程；非交互环境（无 TTY）必须带 --yes，否则不执行并退出 2

退出码：0 成功；1 命令失败（如 trip 不存在）；2 用法/输入错误；
        3 数据文件损坏（原文件已改名 *.corrupt-* 保留，详见 stderr）
数据目录：$TRAVEL_PLANNER_HOME，缺省 ~/.travel_planner"""


def _fail(msg: str, code: int = 2) -> NoReturn:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def _utf8_stdio() -> None:
    """stdin/stdout/stderr 统一 UTF-8（Windows 非 UTF-8 代码页下中文不乱码）。best-effort。"""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:  # noqa: BLE001 - 已读过数据等情况，忽略
                pass


def _parse_opts(argv: List[str], value_flags: Tuple[str, ...] = (),
                bool_flags: Tuple[str, ...] = ()) -> Dict[str, Any]:
    """极简选项解析：--flag VALUE / --flag=VALUE / --bool。未知参数 → exit 2。"""
    opts: Dict[str, Any] = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        name, eq, inline = arg.partition("=")
        if name in value_flags:
            if eq:
                opts[name] = inline
                i += 1
            elif i + 1 < len(argv):
                opts[name] = argv[i + 1]
                i += 2
            else:
                _fail(f"{name} 需要一个参数")
        elif arg in bool_flags:
            opts[arg] = True
            i += 1
        else:
            _fail(f"未知参数: {arg!r}（见 usage：不带参数运行 travel_db.py）")
    return opts


def _read_json_object_arg(opts: Dict[str, Any]) -> Dict[str, Any]:
    """从 --file F（"-" 表示 stdin）或 stdin 读一个 JSON 对象；任何问题都 exit 2，不 traceback。"""
    src = opts.get("--file")
    try:
        if src and src != "-":
            with open(src, "r", encoding="utf-8") as f:
                text = f.read()
        else:
            if sys.stdin is None or sys.stdin.closed:
                _fail("没有可用的 stdin，请用 --file F 传入 JSON")
            if sys.stdin.isatty():
                print("从 stdin 读取 JSON 对象（输入完按 Ctrl-D 结束），或改用 --file F",
                      file=sys.stderr)
            text = sys.stdin.read()
    except OSError as e:
        _fail(f"无法读取输入: {e}")
    except UnicodeDecodeError as e:
        _fail(f"输入不是 UTF-8 文本: {e}")
    text = text.lstrip("\ufeff").strip()
    if not text:
        _fail("输入为空：请通过 stdin 或 --file 提供一个 JSON 对象")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        _fail(f"输入不是合法 JSON: {e}")
    if not isinstance(data, dict):
        _fail(f"输入必须是 JSON 对象（{{...}}），实际是 {type(data).__name__}")
    return data


def _dump(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


def _dispatch(command: str, rest: List[str]) -> int:
    if command == "is_initialized":
        print("true" if is_initialized() else "false")
        return 0

    if command == "get_preferences":
        print(_dump(get_preferences()))
        return 0

    if command == "get_trips":
        status = rest[0] if rest else "all"
        try:
            data = get_trips(status)
        except TravelDbCorruptError:
            raise  # 数据损坏是 3，不是用法错误 2（它也是 ValueError 子类，必须先接住）
        except ValueError as e:
            _fail(str(e))
        print(_dump(data))
        return 0

    if command == "save_preferences":
        opts = _parse_opts(rest, value_flags=("--file",))
        data = _read_json_object_arg(opts)
        save_preferences(data)
        print(f"saved {len(data)} keys")
        return 0

    if command == "add_trip":
        opts = _parse_opts(rest, value_flags=("--file", "--status"))
        status = opts.get("--status", "current")
        if status not in TRIP_STATUS_KEYS:
            _fail(f"未知行程状态: {status!r}，可选：{sorted(TRIP_STATUS_KEYS)}")
        data = _read_json_object_arg(opts)
        try:
            trip_id = add_trip(data, status=status)
        except TravelDbCorruptError:
            raise  # 同上：数据损坏走退出码 3
        except (ValueError, TypeError) as e:
            _fail(str(e))
        print(trip_id)
        return 0

    if command == "locked":
        if len(rest) < 1:
            print("Usage: python3 travel_db.py locked <trip_id>")
            return 1
        print(_dump(get_locked(rest[0])))
        return 0

    if command == "lock":
        if len(rest) < 2:
            print("Usage: python3 travel_db.py lock <trip_id> \"<已确认安排>\"")
            return 1
        ok = lock_item(rest[0], rest[1])
        print("locked" if ok else "error: trip not found or empty item")
        return 0 if ok else 1

    if command == "unlock":
        if len(rest) < 2:
            print("Usage: python3 travel_db.py unlock <trip_id> <序号>")
            return 1
        try:
            idx = int(rest[1])
        except ValueError:
            print("error: 序号必须是整数（见 locked 输出，从 0 起）")
            return 1
        ok = unlock_item(rest[0], idx)
        print("unlocked" if ok else "error: trip not found or bad index")
        return 0 if ok else 1

    if command == "reset":
        opts = _parse_opts(rest, bool_flags=("--yes",))
        if not opts.get("--yes"):
            interactive = sys.stdin is not None and not sys.stdin.closed and sys.stdin.isatty()
            if not interactive:
                _fail("reset 会删除全部偏好与行程数据（不可恢复）；"
                      "非交互环境请显式加 --yes 确认：python3 travel_db.py reset --yes")
            try:
                confirm = input("Are you sure you want to reset all travel data? (yes/no): ")
            except EOFError:
                confirm = ""
            if confirm.strip().lower() != "yes":
                print("Reset cancelled.")
                return 0
        reset_all()
        print("All travel data has been reset.")
        return 0

    _fail(f"Unknown command: {command}")


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    _utf8_stdio()
    if not args:
        print(USAGE)
        return 1
    if args[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    try:
        return _dispatch(args[0], args[1:])
    except TravelDbCorruptError as e:
        print(f"error: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
