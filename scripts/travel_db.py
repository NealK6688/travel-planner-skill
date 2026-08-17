#!/usr/bin/env python3
"""
Travel Planner Database Manager

Manages user travel preferences, past trips, and current trip plans.
"""

import json
import os
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional

# 数据目录解析（跨平台可移植，不绑定任何 agent 运行时）：
#   1. 环境变量 TRAVEL_PLANNER_HOME（宿主可显式指定）
#   2. 缺省 ~/.travel_planner（不绑 .claude 等特定运行时目录）
DB_DIR = Path(
    os.environ.get("TRAVEL_PLANNER_HOME")
    or (Path.home() / ".travel_planner")
)
PREFERENCES_FILE = DB_DIR / "preferences.json"
TRIPS_FILE = DB_DIR / "trips.json"


def _lock_down(path: Path, mode: int) -> None:
    """收紧权限：偏好/行程含个人信息，仅本人可读写（目录 0700 / 文件 0600）。
    显式 chmod 而非依赖 mkdir(mode=)，避免 umask 影响。best-effort（非 POSIX 环境静默跳过）。"""
    try:
        os.chmod(path, mode)
    except (OSError, NotImplementedError):
        pass


def ensure_db_files() -> None:
    """Ensure all database files exist."""
    DB_DIR.mkdir(parents=True, exist_ok=True)
    _lock_down(DB_DIR, 0o700)

    if not PREFERENCES_FILE.exists():
        default_prefs = {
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
        PREFERENCES_FILE.write_text(json.dumps(default_prefs, indent=2))
        _lock_down(PREFERENCES_FILE, 0o600)

    if not TRIPS_FILE.exists():
        default_trips = {
            "current_trips": [],
            "upcoming_trips": [],
            "past_trips": [],
            "trip_ideas": []
        }
        TRIPS_FILE.write_text(json.dumps(default_trips, indent=2))
        _lock_down(TRIPS_FILE, 0o600)


def load_json(file_path: Path) -> Dict[str, Any]:
    """Load JSON from file."""
    ensure_db_files()
    try:
        with open(file_path, 'r') as f:
            return json.load(f)
    except (json.JSONDecodeError, FileNotFoundError):
        return {}


def save_json(file_path: Path, data: Dict[str, Any]) -> None:
    """Save JSON to file."""
    ensure_db_files()
    with open(file_path, 'w') as f:
        json.dump(data, f, indent=2)
    _lock_down(file_path, 0o600)  # 每次写入后确保仅本人可读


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
    """Save user travel preferences."""
    prefs = load_json(PREFERENCES_FILE)
    prefs.update(preferences)
    prefs["initialized"] = True
    prefs["last_updated"] = datetime.now().isoformat()
    save_json(PREFERENCES_FILE, prefs)


def update_preference(key: str, value: Any) -> None:
    """Update a specific preference."""
    prefs = load_json(PREFERENCES_FILE)
    prefs[key] = value
    prefs["last_updated"] = datetime.now().isoformat()
    save_json(PREFERENCES_FILE, prefs)


def add_to_bucket_list(destination: str, notes: str = "") -> None:
    """Add destination to bucket list."""
    prefs = load_json(PREFERENCES_FILE)
    if "bucket_list" not in prefs:
        prefs["bucket_list"] = []

    prefs["bucket_list"].append({
        "destination": destination,
        "notes": notes,
        "added_at": datetime.now().isoformat()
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


def _iter_trip_lists(trips: Dict[str, Any]):
    """遍历所有状态的行程列表（旧数据文件可能缺某个 key，用 get 兼容）。"""
    for key in ("current_trips", "upcoming_trips", "past_trips", "trip_ideas"):
        yield trips.get(key, [])


def get_trips(status: str = "all") -> Dict[str, List[Dict]]:
    """
    Get trips by status.

    Args:
        status: "current", "upcoming", "past", "ideas", or "all"
    """
    trips = load_json(TRIPS_FILE)

    if status == "all":
        return trips
    key_map = {**{s: k for s, k in TRIP_STATUS_KEYS.items()}, "ideas": "trip_ideas"}
    if status in key_map:
        key = key_map[status]
        return {key: trips.get(key, [])}
    return {}


def add_trip(trip: Dict[str, Any], status: str = "current") -> str:
    """
    Add a new trip.

    Args:
        trip: Trip data
        status: "idea" / "upcoming" / "current" / "past"

    Returns:
        Trip ID

    未知 status 直接 ValueError——历史 bug：曾静默忽略未知状态，返回"成功"的
    trip_id 但数据根本没落盘（upcoming 假保存）。禁止复现。
    """
    if status not in TRIP_STATUS_KEYS:
        raise ValueError(
            f"未知行程状态: {status!r}，可选：{sorted(TRIP_STATUS_KEYS)}。"
            "不做静默忽略——否则会返回 ID 但数据不落盘。")

    trips = load_json(TRIPS_FILE)

    trip_id = str(datetime.now().timestamp())
    trip["id"] = trip_id
    trip["created_at"] = datetime.now().isoformat()

    trips.setdefault(TRIP_STATUS_KEYS[status], []).append(trip)

    save_json(TRIPS_FILE, trips)
    return trip_id


def update_trip(trip_id: str, updates: Dict[str, Any]) -> bool:
    """Update a trip.

    注意：`locked` 字段不接受经由本函数修改——锁定/解锁只能走
    lock_item() / unlock_item()，防止批量更新静默冲掉用户已确认的安排。
    """
    updates = {k: v for k, v in updates.items() if k != "locked"}
    trips = load_json(TRIPS_FILE)

    for trip_list in _iter_trip_lists(trips):
        for trip in trip_list:
            if trip.get("id") == trip_id:
                trip.update(updates)
                trip["updated_at"] = datetime.now().isoformat()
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
    """Add an item to trip itinerary（current 与 upcoming 均可——出发前排程是常态）."""
    trips = load_json(TRIPS_FILE)

    for trip in [*trips.get("current_trips", []), *trips.get("upcoming_trips", [])]:
        if trip.get("id") == trip_id:
            if "itinerary" not in trip:
                trip["itinerary"] = []

            item["id"] = datetime.now().timestamp()
            trip["itinerary"].append(item)

            # Sort by date
            trip["itinerary"].sort(key=lambda x: x.get("date", ""))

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
    trips = load_json(TRIPS_FILE)
    for trip_list in _iter_trip_lists(trips):
        for trip in trip_list:
            if trip.get("id") == trip_id:
                locked = trip.setdefault("locked", [])
                locked.append({
                    "item": str(item).strip(),
                    "locked_at": datetime.now().isoformat()
                })
                save_json(TRIPS_FILE, trips)
                return True
    return False


def unlock_item(trip_id: str, index: int) -> bool:
    """按序号解锁（序号从 0 起，见 get_locked() / CLI `locked` 输出）。"""
    trips = load_json(TRIPS_FILE)
    for trip_list in _iter_trip_lists(trips):
        for trip in trip_list:
            if trip.get("id") == trip_id:
                locked = trip.get("locked", [])
                if 0 <= index < len(locked):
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
    """Reset all data (use with caution)."""
    for file_path in [PREFERENCES_FILE, TRIPS_FILE]:
        if file_path.exists():
            file_path.unlink()
    ensure_db_files()


# ============================================================================
# CLI INTERFACE
# ============================================================================

if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Travel Planner Database Manager")
        print("\nUsage:")
        print("  python3 travel_db.py is_initialized")
        print("  python3 travel_db.py get_preferences")
        print("  python3 travel_db.py get_trips [current|upcoming|past|ideas|all]")
        print("  python3 travel_db.py locked <trip_id>")
        print("  python3 travel_db.py lock <trip_id> \"<已确认安排>\"")
        print("  python3 travel_db.py unlock <trip_id> <序号>")
        print("  python3 travel_db.py reset")
        sys.exit(1)

    command = sys.argv[1]

    if command == "is_initialized":
        print("true" if is_initialized() else "false")
    elif command == "get_preferences":
        print(json.dumps(get_preferences(), indent=2))
    elif command == "get_trips":
        status = sys.argv[2] if len(sys.argv) > 2 else "all"
        print(json.dumps(get_trips(status), indent=2))
    elif command == "locked":
        if len(sys.argv) < 3:
            print("Usage: python3 travel_db.py locked <trip_id>")
            sys.exit(1)
        print(json.dumps(get_locked(sys.argv[2]), indent=2, ensure_ascii=False))
    elif command == "lock":
        if len(sys.argv) < 4:
            print("Usage: python3 travel_db.py lock <trip_id> \"<已确认安排>\"")
            sys.exit(1)
        ok = lock_item(sys.argv[2], sys.argv[3])
        print("locked" if ok else "error: trip not found or empty item")
        sys.exit(0 if ok else 1)
    elif command == "unlock":
        if len(sys.argv) < 4:
            print("Usage: python3 travel_db.py unlock <trip_id> <序号>")
            sys.exit(1)
        try:
            idx = int(sys.argv[3])
        except ValueError:
            print("error: 序号必须是整数（见 locked 输出，从 0 起）")
            sys.exit(1)
        ok = unlock_item(sys.argv[2], idx)
        print("unlocked" if ok else "error: trip not found or bad index")
        sys.exit(0 if ok else 1)
    elif command == "reset":
        confirm = input("Are you sure you want to reset all travel data? (yes/no): ")
        if confirm.lower() == "yes":
            reset_all()
            print("All travel data has been reset.")
        else:
            print("Reset cancelled.")
    else:
        print(f"Unknown command: {command}")
        sys.exit(1)
