#!/usr/bin/env python3
"""plan_generator 输入校验 eval：缺关键输入必须 ValueError（禁静默默认值），
预算分解带 10-20% 应急预留，占位行程生成器已删除且不得复现。纯标准库。

运行：python3 tests/test_plan_generator.py
"""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import plan_generator as pg  # noqa: E402


class TestBudget(unittest.TestCase):
    def test_valid_breakdown(self):
        b = pg.calculate_budget_breakdown(2500, 7, "mid-range", currency="USD")
        self.assertEqual(b["total_budget"], 2500)
        self.assertEqual(b["currency"], "USD")
        self.assertEqual(b["duration_days"], 7)
        # 规则 4：预算是硬约束——reserve 从总预算内扣，分类合计 + reserve = 总预算
        categories = sum(v["total"] for v in b["breakdown"].values())
        self.assertAlmostEqual(b["reserve"]["amount"], 375.0, places=2)  # 默认 15%
        self.assertAlmostEqual(categories + b["reserve"]["amount"], 2500, delta=1)
        self.assertLessEqual(categories, 2500)
        self.assertAlmostEqual(b["allocatable"], 2125.0, places=2)

    def test_reserve_never_exceeds_budget(self):
        """回归：曾把 reserve 加在分类满额之外 → 实际计划 110-120% 预算。"""
        for rate in (0.10, 0.20):
            b = pg.calculate_budget_breakdown(1000, 5, "budget",
                                              currency="CNY", reserve_rate=rate)
            categories = sum(v["total"] for v in b["breakdown"].values())
            self.assertAlmostEqual(categories + b["reserve"]["amount"], 1000, delta=1)

    def test_reserve_rate_bounds(self):
        for bad in (0.05, 0.30, -0.1):
            with self.assertRaises(ValueError):
                pg.calculate_budget_breakdown(2500, 7, "mid-range",
                                              currency="USD", reserve_rate=bad)

    def test_zero_budget_raises(self):
        """禁止静默按预算 0 生成看似合理的全零分解。"""
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(0, 7, "mid-range", currency="USD")
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(-100, 7, "mid-range", currency="USD")

    def test_zero_days_raises(self):
        """禁止静默按默认 7 天算——天数必须由日期推导后显式传入。"""
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(2500, 0, "mid-range", currency="USD")

    def test_missing_currency_raises(self):
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(2500, 7, "mid-range")
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(2500, 7, "mid-range", currency="  ")

    def test_unknown_level_raises(self):
        """未知住宿档不做静默回退 mid-range。"""
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(2500, 7, "ultra-lux", currency="USD")


class TestPacking(unittest.TestCase):
    def test_valid_checklist(self):
        c = pg.generate_packing_checklist("tropical", 7, ["beach"])
        self.assertIn("Passport", c["essentials"])
        self.assertTrue(any("Swimsuit" in i for i in c["clothing"]))
        self.assertTrue(any("Snorkel" in i for i in c["activities"]))

    def test_empty_climate_raises(self):
        """气候必须先查（web search），不许猜。"""
        with self.assertRaises(ValueError):
            pg.generate_packing_checklist("", 7, [])

    def test_zero_days_raises(self):
        with self.assertRaises(ValueError):
            pg.generate_packing_checklist("tropical", 0, [])


class TestPreTrip(unittest.TestCase):
    def test_valid_future_date(self):
        future = (datetime.now() + timedelta(days=100)).strftime("%Y-%m-%d")
        cl = pg.generate_pre_trip_checklist("Spain", future)
        self.assertTrue(cl)
        self.assertEqual(cl[-1]["timeline"], "Day before departure")

    def test_bad_date_raises(self):
        """空/坏日期不再静默按'今天+30 天'——那会生成错误的倒排时间线。"""
        for bad in ("", "not-a-date", None):
            with self.assertRaises(ValueError):
                pg.generate_pre_trip_checklist("Spain", bad)

    def test_past_date_raises(self):
        with self.assertRaises(ValueError):
            pg.generate_pre_trip_checklist("Spain", "2020-01-01")


class TestDeadCodeGone(unittest.TestCase):
    def test_itinerary_generator_removed(self):
        """占位行程生成器（输出 'to be customized' 假日程）已删，不得复现——
        行程内容由 agent 撰写（plan-generation.md §A），不由脚本生成。"""
        for gone in ("generate_daily_itinerary", "generate_trip_plan"):
            self.assertFalse(hasattr(pg, gone), f"{gone} 应已删除")

    def test_no_placeholder_strings_in_scripts(self):
        """全脚本目录扫描：不允许占位行程字符串残留。"""
        for py in sorted((ROOT / "scripts").glob("*.py")):
            src = py.read_text(encoding="utf-8", errors="ignore").lower()
            self.assertNotIn("to be customized", src,
                             f"{py.name} 含 'to be customized' 占位残留")


if __name__ == "__main__":
    unittest.main(verbosity=2)
