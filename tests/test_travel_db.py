#!/usr/bin/env python3
"""行为 eval：travel_db 核心功能 + 隐私（文件权限、数据隔离）+ 数据完整性（原子写 / 坏文件隔离 /
跨进程锁）+ CLI 写命令。纯标准库，零第三方依赖。

运行：python3 tests/test_travel_db.py
每个用例用独立临时 TRAVEL_PLANNER_HOME，互不污染，也不碰真实用户数据；子进程 stdin 一律
显式指定（DEVNULL 或管道），永远不会挂在 TTY 上等输入。
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = str(ROOT / "scripts" / "travel_db.py")


def run_cli(args, home, input=None, stdin=None):
    """跑 travel_db CLI，返回 (rc, stdout, stderr)。

    input：喂给 stdin 的文本（管道，非 TTY）；stdin：显式文件对象/DEVNULL；
    二者都不给 → DEVNULL，保证测试永不阻塞在交互提示上。
    """
    env = dict(os.environ, TRAVEL_PLANNER_HOME=home)
    kwargs = {}
    if input is not None:
        kwargs["input"] = input
    else:
        kwargs["stdin"] = subprocess.DEVNULL if stdin is None else stdin
    p = subprocess.run([sys.executable, DB, *args], env=env,
                       capture_output=True, text=True, **kwargs)
    return p.returncode, p.stdout, p.stderr


def import_db(home):
    """在指定 HOME 下 import travel_db 模块（每次重载以刷新路径常量）。"""
    os.environ["TRAVEL_PLANNER_HOME"] = home
    sys.path.insert(0, str(ROOT / "scripts"))
    import importlib
    import travel_db
    importlib.reload(travel_db)
    return travel_db


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class TestCoreBehavior(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tpeval_")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def test_is_initialized_false_on_fresh(self):
        rc, out, _ = run_cli(["is_initialized"], self.home)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), "false")

    def test_preference_roundtrip(self):
        db = import_db(self.home)
        db.save_preferences({"initialized": True, "dietary_restrictions": ["vegetarian"],
                             "pace_preference": "relaxed"})
        prefs = db.get_preferences()
        self.assertTrue(prefs["initialized"])
        self.assertIn("vegetarian", prefs["dietary_restrictions"])
        self.assertEqual(prefs["pace_preference"], "relaxed")

    def test_trip_crud(self):
        db = import_db(self.home)
        tid = db.add_trip({"destination": "Iceland", "budget": 2000, "status": "current"})
        self.assertTrue(tid)
        # get_trips 返回 {"current_trips": [...]}（按 status 过滤的 dict，非裸 list）
        current = db.get_trips("current")["current_trips"]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["destination"], "Iceland")
        got = db.get_trip_by_id(tid)
        self.assertEqual(got["destination"], "Iceland")

    def test_removed_features_absent_from_cli(self):
        """瘦身验证：记账/归档命令必须已移除。"""
        rc, out, _ = run_cli([], self.home)  # 无参数 → usage
        for gone in ("add_expense", "move_trip_to_past", "add_previous_destination"):
            self.assertNotIn(gone, out, f"{gone} 应已从 CLI 移除")

    def test_removed_functions_absent(self):
        """瘦身验证：记账/归档函数不应存在于模块。"""
        db = import_db(self.home)
        for gone in ("add_expense", "move_trip_to_past", "add_previous_destination",
                     "get_trip_expenses", "get_budget_summary", "delete_trip"):
            self.assertFalse(hasattr(db, gone), f"{gone} 应已删除")

    def test_stats_export_removed(self):
        """瘦身验证：stats/export 未被主流程消费，已移除（CLI + 函数均不复现）。"""
        rc, out, _ = run_cli([], self.home)  # 无参数 → usage
        for gone in ("stats", "export"):
            self.assertNotIn(gone, out, f"{gone} 应已从 CLI usage 移除")
        rc2, _, _ = run_cli(["stats"], self.home)
        self.assertNotEqual(rc2, 0, "stats 命令应已不存在")
        db = import_db(self.home)
        for fn in ("get_travel_stats", "export_all"):
            self.assertFalse(hasattr(db, fn), f"{fn} 应已删除")

    def test_lock_unlock_roundtrip(self):
        """修改闭环：锁定项可读可解锁，且 update_trip 不得覆盖 locked。"""
        db = import_db(self.home)
        tid = db.add_trip({"destination": "Iceland"})
        self.assertTrue(db.lock_item(tid, "10/2 DPS→LBJ 航班已出票"))
        locked = db.get_locked(tid)
        self.assertEqual(len(locked), 1)
        self.assertIn("已出票", locked[0]["item"])
        # 数据层兜底：批量更新不得清掉/改写锁定项，其余字段正常更新
        db.update_trip(tid, {"locked": [], "budget": 999})
        self.assertEqual(len(db.get_locked(tid)), 1, "update_trip 不得覆盖 locked")
        self.assertEqual(db.get_trip_by_id(tid)["budget"], 999)
        # 显式解锁才生效
        self.assertTrue(db.unlock_item(tid, 0))
        self.assertEqual(db.get_locked(tid), [])
        # 空内容/坏序号拒绝
        self.assertFalse(db.lock_item(tid, "  "))
        self.assertFalse(db.unlock_item(tid, 5))

    def test_upcoming_status_roundtrip(self):
        """回归：status='upcoming' 曾返回 ID 但不落盘（假保存），且文档宣称支持。"""
        db = import_db(self.home)
        tid = db.add_trip({"destination": "Komodo"}, status="upcoming")
        got = db.get_trips("upcoming")["upcoming_trips"]
        self.assertEqual(len(got), 1, "upcoming 行程必须真实落盘")
        self.assertEqual(db.get_trip_by_id(tid)["destination"], "Komodo")
        # 出发前排程是常态：itinerary 与锁定对 upcoming 同样可用
        self.assertTrue(db.add_itinerary_item(tid, {"date": "2026-10-03", "activity": "船宿登船"}))
        self.assertTrue(db.lock_item(tid, "船宿已付款"))
        self.assertEqual(len(db.get_locked(tid)), 1)

    def test_unknown_status_raises(self):
        """未知状态必须报错，不许静默忽略后返回假 ID。"""
        db = import_db(self.home)
        with self.assertRaises(ValueError):
            db.add_trip({"destination": "X"}, status="someday")
        for lst in db.get_trips("all").values():
            self.assertEqual(lst, [], "报错路径不得留下任何残留数据")
        # get_trips 同样不吞未知状态（曾静默返回 {}）
        with self.assertRaises(ValueError):
            db.get_trips("someday")

    def test_lock_cli(self):
        """CLI lock/locked/unlock 往返。"""
        db = import_db(self.home)
        tid = db.add_trip({"destination": "Iceland"})
        rc, out, _ = run_cli(["lock", tid, "酒店已付款"], self.home)
        self.assertEqual(rc, 0, out)
        rc, out, _ = run_cli(["locked", tid], self.home)
        self.assertEqual(rc, 0)
        self.assertIn("酒店已付款", out)
        rc, out, _ = run_cli(["unlock", tid, "0"], self.home)
        self.assertEqual(rc, 0, out)
        rc, out, _ = run_cli(["locked", tid], self.home)
        self.assertEqual(out.strip(), "[]")

    def test_ids_are_strings_and_inputs_not_mutated(self):
        """trip / itinerary 的 id 一律字符串；add_trip / add_itinerary_item 不改调用方的 dict。"""
        db = import_db(self.home)
        trip = {"destination": "Oslo"}
        tid = db.add_trip(trip)
        self.assertIsInstance(tid, str)
        self.assertEqual(trip, {"destination": "Oslo"}, "调用方 dict 不得被塞入 id/created_at")
        item = {"date": "2026-10-03", "activity": "峡湾"}
        self.assertTrue(db.add_itinerary_item(tid, item))
        self.assertEqual(item, {"date": "2026-10-03", "activity": "峡湾"})
        stored = db.get_itinerary(tid)[0]
        self.assertIsInstance(stored["id"], str)
        self.assertEqual(db.get_trip_by_id(tid)["id"], tid)


class TestDataIntegrity(unittest.TestCase):
    """H1/M11/M12：原子写、坏文件隔离、跨进程锁、UTF-8 落盘。"""
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tpevali_")
        self.trips_file = Path(self.home) / "trips.json"

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def test_corrupt_trips_file_quarantined_and_raises(self):
        """坏 JSON：抛 TravelDbCorruptError（ValueError 子类），原文件改名 .corrupt-* 原样保留，
        绝不当 {} 静默覆盖；之后可以继续用（以空数据重建）。"""
        db = import_db(self.home)
        db.add_trip({"destination": "Rome"})
        garbage = b'{"current_trips": [{"id": "1", "destination": "Ro'  # 模拟写到一半崩溃
        self.trips_file.write_bytes(garbage)

        with self.assertRaises(db.TravelDbCorruptError) as ctx:
            db.get_trips("all")
        self.assertIsInstance(ctx.exception, ValueError)

        backups = sorted(Path(self.home).glob("trips.json.corrupt-*"))
        self.assertEqual(len(backups), 1, f"坏文件必须被改名保留恰好一份，实际 {backups}")
        self.assertEqual(backups[0].read_bytes(), garbage, "备份必须与原坏文件字节一致")
        msg = str(ctx.exception)
        self.assertIn(str(self.trips_file), msg)
        self.assertIn(str(backups[0]), msg)
        self.assertIn("保留", msg)
        self.assertFalse(self.trips_file.exists(), "坏文件应已被移走，而不是留在原地")

        # 继续可用：空数据重建；备份不受后续写入影响
        tid = db.add_trip({"destination": "Paris"})
        self.assertEqual(db.get_trip_by_id(tid)["destination"], "Paris")
        self.assertEqual(backups[0].read_bytes(), garbage)

    def test_non_object_json_is_corrupt(self):
        """顶层不是对象（如 []）同样算损坏：隔离 + 报错，不返回 {}。"""
        db = import_db(self.home)
        run_cli(["is_initialized"], self.home)  # 触发创建
        self.trips_file.write_text("[]", encoding="utf-8")
        with self.assertRaises(db.TravelDbCorruptError):
            db.get_trips("current")
        self.assertEqual(len(list(Path(self.home).glob("trips.json.corrupt-*"))), 1)
        # preferences.json 不受牵连
        self.assertFalse(db.is_initialized())
        self.assertEqual(list(Path(self.home).glob("preferences.json.corrupt-*")), [])

    def test_cli_corrupt_exit_code_no_traceback(self):
        """CLI 遇到坏文件：退出 3、stderr 带备份路径、不 traceback。"""
        run_cli(["is_initialized"], self.home)
        self.trips_file.write_bytes(b"{not json")
        rc, out, err = run_cli(["get_trips"], self.home)
        self.assertEqual(rc, 3, err)
        self.assertNotIn("Traceback", err)
        self.assertIn(".corrupt-", err)
        self.assertEqual(out, "")

    def test_failed_write_leaves_file_byte_identical(self):
        """H1 回归：序列化失败（datetime 值）→ TypeError，trips.json 字节不变、无临时文件残留，
        历史行程仍在。"""
        db = import_db(self.home)
        db.add_trip({"destination": "Rome"})
        before = self.trips_file.read_bytes()

        caller = {"destination": "Bad", "when": datetime.now()}  # datetime 不可 JSON 序列化
        with self.assertRaises(TypeError):
            db.add_trip(caller)

        self.assertEqual(self.trips_file.read_bytes(), before, "失败写入不得改变原文件一个字节")
        leftovers = [p.name for p in Path(self.home).iterdir() if ".tmp-" in p.name]
        self.assertEqual(leftovers, [], "不得残留临时文件")
        self.assertNotIn("id", caller)
        self.assertNotIn("created_at", caller)
        # 再写一条，Rome 不能消失（历史 bug：半截文件被当 {} 后整包覆盖）
        db.add_trip({"destination": "Paris"})
        dests = [t["destination"] for t in db.get_trips("current")["current_trips"]]
        self.assertEqual(dests, ["Rome", "Paris"])

    def test_file_content_is_utf8_unescaped(self):
        """M12：落盘 UTF-8 且 ensure_ascii=False（中文可直接读/手改），读回一致。"""
        db = import_db(self.home)
        tid = db.add_trip({"destination": "东京", "note": "夜猫子行程"})
        raw = self.trips_file.read_text(encoding="utf-8")
        self.assertIn("东京", raw)
        self.assertNotIn("\\u4e1c", raw)
        self.assertEqual(db.get_trip_by_id(tid)["destination"], "东京")
        rc, out, _ = run_cli(["get_trips", "current"], self.home)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["current_trips"][0]["note"], "夜猫子行程")

    def test_lock_is_reentrant(self):
        """同进程嵌套加锁不得死锁；锁文件落在数据目录。"""
        db = import_db(self.home)
        with db._locked():
            with db._locked():
                tid = db.add_trip({"destination": "X"})
        self.assertIsNotNone(db.get_trip_by_id(tid))
        self.assertTrue((Path(self.home) / ".lock").exists())

    def test_concurrent_add_trip_no_lost_updates(self):
        """M11：N 个进程同时 add_trip（含首次建库竞争），一条不丢、id 不重。"""
        n = 6
        env = dict(os.environ, TRAVEL_PLANNER_HOME=self.home)
        procs = []
        for i in range(n):
            p = subprocess.Popen([sys.executable, DB, "add_trip"], env=env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
            procs.append(p)
        for i, p in enumerate(procs):  # 先全部喂 stdin，让它们真正并发
            p.stdin.write(json.dumps({"destination": f"T{i}"}).encode("utf-8"))
            p.stdin.close()
        outs = []
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, err.decode("utf-8", "replace"))
            outs.append(out.decode("utf-8").strip())
        self.assertEqual(len(set(outs)), n, "trip_id 必须互不相同")

        rc, out, err = run_cli(["get_trips", "current"], self.home)
        self.assertEqual(rc, 0, err)
        trips = json.loads(out)["current_trips"]
        self.assertEqual(sorted(t["destination"] for t in trips),
                         sorted(f"T{i}" for i in range(n)), "并发写入不得互相覆盖")
        self.assertEqual(sorted(t["id"] for t in trips), sorted(outs))


class TestCliWrites(unittest.TestCase):
    """M5 / LOW：save_preferences、add_trip、reset --yes、get_trips 未知状态。"""
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tpevalc_")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def test_usage_lists_new_commands(self):
        rc, out, _ = run_cli([], self.home)
        self.assertEqual(rc, 1)
        for needle in ("save_preferences", "add_trip", "--status", "reset [--yes]"):
            self.assertIn(needle, out)

    def test_save_preferences_via_stdin(self):
        payload = json.dumps({"budget_level": "mid-range",
                              "dietary_restrictions": ["vegetarian"],
                              "circadian": "夜猫子"}, ensure_ascii=False)
        rc, out, err = run_cli(["save_preferences"], self.home, input=payload)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "saved 3 keys")
        rc, out, _ = run_cli(["get_preferences"], self.home)
        prefs = json.loads(out)
        self.assertTrue(prefs["initialized"])
        self.assertEqual(prefs["budget_level"], "mid-range")
        self.assertEqual(prefs["circadian"], "夜猫子")
        self.assertIn("last_updated", prefs)
        rc, out, _ = run_cli(["is_initialized"], self.home)
        self.assertEqual(out.strip(), "true")

    def test_save_preferences_via_file(self):
        f = Path(self.home) / "in.json"
        f.write_text(json.dumps({"pace_preference": "relaxed"}), encoding="utf-8")
        rc, out, err = run_cli(["save_preferences", "--file", str(f)], self.home)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "saved 1 keys")
        rc, out, _ = run_cli(["get_preferences"], self.home)
        self.assertEqual(json.loads(out)["pace_preference"], "relaxed")

    def test_save_preferences_rejects_bad_input(self):
        """空 / 非 JSON / 非对象 → 退出 2、stderr 有说明、不 traceback、不落盘。"""
        for bad in ("", "not json", "[1, 2]", "42"):
            rc, out, err = run_cli(["save_preferences"], self.home, input=bad)
            self.assertEqual(rc, 2, f"输入 {bad!r} 应退出 2")
            self.assertNotIn("Traceback", err)
            self.assertTrue(err.strip(), "stderr 必须说明原因")
        rc, out, _ = run_cli(["is_initialized"], self.home)
        self.assertEqual(out.strip(), "false", "错误输入不得触发保存")
        rc, _, err = run_cli(["save_preferences", "--file", str(Path(self.home) / "missing.json")],
                             self.home)
        self.assertEqual(rc, 2)
        self.assertNotIn("Traceback", err)

    def test_add_trip_via_stdin_with_status(self):
        rc, out, err = run_cli(["add_trip", "--status", "upcoming"], self.home,
                               input=json.dumps({"destination": "Komodo", "duration_days": 5}))
        self.assertEqual(rc, 0, err)
        tid = out.strip()
        self.assertTrue(tid)
        rc, out, _ = run_cli(["get_trips", "upcoming"], self.home)
        trips = json.loads(out)["upcoming_trips"]
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0]["id"], tid)
        self.assertEqual(trips[0]["destination"], "Komodo")
        # 缺省 status = current
        rc, out, _ = run_cli(["add_trip"], self.home, input=json.dumps({"destination": "Bali"}))
        self.assertEqual(rc, 0)
        rc, out, _ = run_cli(["get_trips", "current"], self.home)
        self.assertEqual(json.loads(out)["current_trips"][0]["destination"], "Bali")
        # 新行程可直接用 CLI 锁定
        rc, out, _ = run_cli(["lock", tid, "船宿已付款"], self.home)
        self.assertEqual(rc, 0, out)

    def test_add_trip_via_file_and_bad_status(self):
        f = Path(self.home) / "trip.json"
        f.write_text(json.dumps({"destination": "Lisbon"}), encoding="utf-8")
        rc, out, err = run_cli(["add_trip", "--file", str(f), "--status=idea"], self.home)
        self.assertEqual(rc, 0, err)
        rc, out, _ = run_cli(["get_trips", "ideas"], self.home)
        self.assertEqual(json.loads(out)["trip_ideas"][0]["destination"], "Lisbon")
        # 未知状态：退出 2，不落盘
        rc, out, err = run_cli(["add_trip", "--status", "someday"], self.home,
                               input=json.dumps({"destination": "X"}))
        self.assertEqual(rc, 2)
        self.assertNotIn("Traceback", err)
        rc, out, _ = run_cli(["get_trips", "all"], self.home)
        total = sum(len(v) for v in json.loads(out).values())
        self.assertEqual(total, 1)
        # 未知选项：退出 2
        rc, _, err = run_cli(["add_trip", "--bogus"], self.home, input="{}")
        self.assertEqual(rc, 2)

    def test_get_trips_unknown_status_exit_2(self):
        rc, out, err = run_cli(["get_trips", "bogus"], self.home)
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.strip())
        self.assertNotIn("Traceback", err)

    def test_reset_requires_yes_when_non_tty(self):
        """非 TTY 且无 --yes：提示并退出 2，不删数据、不 traceback（曾 EOFError）。"""
        run_cli(["add_trip"], self.home, input=json.dumps({"destination": "Keep"}))
        rc, out, err = run_cli(["reset"], self.home, stdin=subprocess.DEVNULL)
        self.assertEqual(rc, 2, err)
        self.assertIn("--yes", err)
        self.assertNotIn("Traceback", err)
        rc, out, _ = run_cli(["get_trips", "current"], self.home)
        self.assertEqual(len(json.loads(out)["current_trips"]), 1, "未确认不得删数据")

    def test_reset_yes(self):
        run_cli(["save_preferences"], self.home, input=json.dumps({"budget_level": "luxury"}))
        run_cli(["add_trip"], self.home, input=json.dumps({"destination": "Gone"}))
        rc, out, err = run_cli(["reset", "--yes"], self.home)
        self.assertEqual(rc, 0, err)
        self.assertIn("reset", out.lower())
        rc, out, _ = run_cli(["get_trips", "all"], self.home)
        for lst in json.loads(out).values():
            self.assertEqual(lst, [])
        rc, out, _ = run_cli(["is_initialized"], self.home)
        self.assertEqual(out.strip(), "false")


class TestPrivacy(unittest.TestCase):
    """隐私 eval：文件权限 + 数据隔离。POSIX only（Windows 跳过权限断言）。"""
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tpevalp_")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    @unittest.skipUnless(os.name == "posix", "权限语义仅 POSIX")
    def test_dir_and_files_locked_down(self):
        run_cli(["is_initialized"], self.home)  # 触发创建
        data_dir = Path(self.home)
        dir_mode = stat.S_IMODE(data_dir.stat().st_mode)
        self.assertEqual(dir_mode, 0o700, f"数据目录应 0700，实际 {oct(dir_mode)}")
        for f in ("preferences.json", "trips.json"):
            p = data_dir / f
            self.assertTrue(p.exists())
            fmode = stat.S_IMODE(p.stat().st_mode)
            self.assertEqual(fmode, 0o600, f"{f} 应 0600，实际 {oct(fmode)}")

    @unittest.skipUnless(os.name == "posix", "权限语义仅 POSIX")
    def test_created_dir_is_private_even_with_permissive_umask(self):
        """自己创建的数据目录 → 0700（不受 umask 022 影响），文件 0600。"""
        target = os.path.join(self.home, "nested", "travel")
        old = os.umask(0o022)  # 子进程继承
        try:
            rc, _, err = run_cli(["is_initialized"], target)
        finally:
            os.umask(old)
        self.assertEqual(rc, 0, err)
        self.assertEqual(_mode(target), 0o700)
        for f in ("preferences.json", "trips.json"):
            self.assertEqual(_mode(os.path.join(target, f)), 0o600)

    @unittest.skipUnless(os.name == "posix", "权限语义仅 POSIX")
    def test_preexisting_dir_keeps_mode(self):
        """M3 回归：TRAVEL_PLANNER_HOME 指向已存在目录（如 agent 工作区）→ 目录权限一字不动，
        只有我们写出的文件是 0600。"""
        os.chmod(self.home, 0o755)
        rc, _, err = run_cli(["is_initialized"], self.home)
        self.assertEqual(rc, 0, err)
        db = import_db(self.home)
        db.add_trip({"destination": "Shared"})
        db.save_preferences({"budget_level": "budget"})
        self.assertEqual(_mode(self.home), 0o755, "预先存在的目录不得被 chmod")
        for f in ("preferences.json", "trips.json"):
            self.assertEqual(_mode(os.path.join(self.home, f)), 0o600)

    def test_env_isolates_data(self):
        """TRAVEL_PLANNER_HOME 隔离：写入只落到指定目录，不碰默认 ~/.travel_planner。"""
        db = import_db(self.home)
        db.add_trip({"destination": "Nowhere", "status": "current"})
        self.assertTrue((Path(self.home) / "trips.json").exists())
        # 断言默认目录未被本次测试创建/污染
        self.assertIn(self.home, str(db.TRIPS_FILE))


if __name__ == "__main__":
    unittest.main(verbosity=2)
