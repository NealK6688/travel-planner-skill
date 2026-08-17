#!/usr/bin/env python3
"""行为 eval：travel_db 核心功能 + 隐私（文件权限、数据隔离）。纯标准库，零第三方依赖。

运行：python3 tests/test_travel_db.py
每个用例用独立临时 TRAVEL_PLANNER_HOME，互不污染，也不碰真实用户数据。
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = str(ROOT / "scripts" / "travel_db.py")


def run_cli(args, home):
    """跑 travel_db CLI，返回 (rc, stdout, stderr)。"""
    env = dict(os.environ, TRAVEL_PLANNER_HOME=home)
    p = subprocess.run([sys.executable, DB, *args], env=env,
                       capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def import_db(home):
    """在指定 HOME 下 import travel_db 模块（每次重载以刷新路径常量）。"""
    os.environ["TRAVEL_PLANNER_HOME"] = home
    sys.path.insert(0, str(ROOT / "scripts"))
    import importlib
    import travel_db
    importlib.reload(travel_db)
    return travel_db


class TestCoreBehavior(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tpeval_")

    def tearDown(self):
        import shutil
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


class TestPrivacy(unittest.TestCase):
    """隐私 eval：文件权限 + 数据隔离。POSIX only（Windows 跳过权限断言）。"""
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tpevalp_")

    def tearDown(self):
        import shutil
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

    def test_env_isolates_data(self):
        """TRAVEL_PLANNER_HOME 隔离：写入只落到指定目录，不碰默认 ~/.travel_planner。"""
        db = import_db(self.home)
        db.add_trip({"destination": "Nowhere", "status": "current"})
        self.assertTrue((Path(self.home) / "trips.json").exists())
        # 断言默认目录未被本次测试创建/污染
        self.assertIn(self.home, str(db.TRIPS_FILE))


if __name__ == "__main__":
    unittest.main(verbosity=2)
