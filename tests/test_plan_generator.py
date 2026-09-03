#!/usr/bin/env python3
"""plan_generator 输入校验 eval：缺关键输入必须 ValueError（禁静默默认值），
预算分解带 10-20% 应急预留且分类合计 + 预留 == 总预算精确到分，装备清单输出确定性，
出发日期接受带时区的 ISO 串，占位行程生成器已删除且不得复现。纯标准库。

运行：python3 tests/test_plan_generator.py
"""
import json
import os
import subprocess
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import plan_generator as pg  # noqa: E402

CATEGORIES = ("accommodation", "food", "activities", "transportation", "miscellaneous")


def _exact_sum(b):
    """分类合计 + reserve，用 Decimal(str()) 精确到分相加（浮点 sum 会有 1e-13 级噪声）。"""
    return (sum(Decimal(str(v["total"])) for v in b["breakdown"].values())
            + Decimal(str(b["reserve"]["amount"])))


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
        self.assertEqual(tuple(b["breakdown"]), CATEGORIES, "分类键与顺序固定")
        self.assertEqual(b["allocation_source"], "preset:mid-range")

    def test_reserve_never_exceeds_budget(self):
        """回归：曾把 reserve 加在分类满额之外 → 实际计划 110-120% 预算。"""
        for rate in (0.10, 0.20):
            b = pg.calculate_budget_breakdown(1000, 5, "budget",
                                              currency="CNY", reserve_rate=rate)
            categories = sum(v["total"] for v in b["breakdown"].values())
            self.assertAlmostEqual(categories + b["reserve"]["amount"], 1000, delta=1)

    def test_exact_sum_for_awkward_totals(self):
        """README 承诺：分类合计 + 预留 == 总预算，精确到分（不是 ±0.01）。"""
        totals = (1234.56, 999.99, 1000, 0.01, 0.07, 7, 123456.78, 33.33, 1e6 + 0.01)
        for total in totals:
            for level in sorted(pg.PRESET_ALLOCATIONS):
                for rate in (0.10, 0.15, 0.2):
                    b = pg.calculate_budget_breakdown(total, 3, level, currency="SGD",
                                                      reserve_rate=rate)
                    self.assertEqual(_exact_sum(b), Decimal(str(total)),
                                     f"total={total} level={level} rate={rate}: {b['breakdown']}")
                    for v in b["breakdown"].values():
                        self.assertGreaterEqual(v["total"], 0)
                        # 每项已取整到分
                        self.assertEqual(Decimal(str(v["total"])).as_tuple().exponent >= -2, True)
                    self.assertIn(b["rounding"]["remainder_to"], CATEGORIES)
                    self.assertLessEqual(abs(b["rounding"]["amount"]), 0.03)

    def test_custom_allocations(self):
        """M6：按目的地微调占比（文档 §B 调整原则）——传 allocations 即生效且仍精确加总。"""
        custom = {"accommodation": 0.30, "food": 0.30, "activities": 0.25,
                  "transportation": 0.10, "miscellaneous": 0.05}
        b = pg.calculate_budget_breakdown(1234.56, 7, "mid-range", currency="EUR",
                                          allocations=custom)
        self.assertEqual(b["allocation_source"], "custom")
        self.assertEqual(_exact_sum(b), Decimal("1234.56"))
        self.assertAlmostEqual(b["breakdown"]["food"]["percentage"], 30.0)
        self.assertAlmostEqual(b["breakdown"]["accommodation"]["percentage"], 30.0)
        # 并列最大占比（住 30% / 食 30%）→ 余数归顺序靠前的 accommodation
        self.assertEqual(b["rounding"]["remainder_to"], "accommodation")
        # 极端占比（某类 0）也不得出现负数
        skewed = {"accommodation": 0.0, "food": 1.0, "activities": 0.0,
                  "transportation": 0.0, "miscellaneous": 0.0}
        b2 = pg.calculate_budget_breakdown(999.99, 2, "budget", currency="USD",
                                           allocations=skewed)
        self.assertEqual(_exact_sum(b2), Decimal("999.99"))
        self.assertEqual(b2["breakdown"]["food"]["total"], b2["allocatable"])
        for k in CATEGORIES:
            self.assertGreaterEqual(b2["breakdown"][k]["total"], 0)

    def test_invalid_allocations_rejected(self):
        base = {"accommodation": 0.35, "food": 0.25, "activities": 0.25,
                "transportation": 0.10, "miscellaneous": 0.05}
        missing = {k: v for k, v in base.items() if k != "food"}
        extra = dict(base, tips=0.0)
        negative = dict(base, food=-0.05, accommodation=0.65)
        low = dict(base, food=0.24)                 # 合计 0.99
        high = dict(base, food=0.26)                # 合计 1.01
        boolean = dict(base, food=True, accommodation=0.0, activities=0.0,
                       transportation=0.0, miscellaneous=0.0)
        nan = dict(base, food=float("nan"))
        for bad in (missing, extra, negative, low, high, boolean, nan,
                    [0.35, 0.25, 0.25, 0.10, 0.05], "mid-range", 1.0):
            with self.assertRaises(ValueError, msg=f"应拒绝 {bad!r}"):
                pg.calculate_budget_breakdown(2500, 7, "mid-range", currency="USD",
                                              allocations=bad)
        # 误差在 1e-6 内允许（浮点噪声）
        ok = dict(base, food=0.25 + 1e-9)
        pg.calculate_budget_breakdown(2500, 7, "mid-range", currency="USD", allocations=ok)

    def test_bool_and_subcent_rejected(self):
        """bool 是 int 子类，True 当 1 用是隐蔽错误；预算精度超过分也拒绝。"""
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(True, 7, "mid-range", currency="USD")
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(2500, True, "mid-range", currency="USD")
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(2500, 7, "mid-range", currency="USD", reserve_rate=True)
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(1234.567, 7, "mid-range", currency="USD")
        with self.assertRaises(ValueError):
            pg.calculate_budget_breakdown(float("inf"), 7, "mid-range", currency="USD")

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
        self.assertEqual(tuple(c), ("essentials", "clothing", "toiletries", "technology", "activities"))

    def test_empty_climate_raises(self):
        """气候必须先查（web search），不许猜。"""
        with self.assertRaises(ValueError):
            pg.generate_packing_checklist("", 7, [])

    def test_zero_days_raises(self):
        with self.assertRaises(ValueError):
            pg.generate_packing_checklist("tropical", 0, [])

    def test_order_deterministic_across_calls_and_hash_seeds(self):
        """LOW 回归：曾用 list(set()) 去重，顺序随进程/PYTHONHASHSEED 漂移。"""
        args = ("warm Mediterranean", 10, ["beach", "hiking", "formal dinner", "beach"])
        self.assertEqual(pg.generate_packing_checklist(*args),
                         pg.generate_packing_checklist(*args))
        code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import plan_generator as pg; "
                "print(json.dumps(pg.generate_packing_checklist('warm Mediterranean', 10, "
                "['beach', 'hiking', 'formal dinner', 'beach'])))")
        outputs = set()
        for seed in ("1", "2", "31337"):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            p = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts")],
                               env=env, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            outputs.add(p.stdout.strip())
        self.assertEqual(len(outputs), 1, "不同 PYTHONHASHSEED 下输出必须逐字一致")
        # 类内无重复（beach 传两次、Swimsuit 同类只出现一次）
        c = pg.generate_packing_checklist(*args)
        for cat, items in c.items():
            self.assertEqual(len(items), len(set(items)), f"{cat} 内有重复")
        self.assertEqual(c["activities"].count("Swimsuit"), 1)
        # 顺序 = 首次出现顺序：beach 装备先于 hiking
        self.assertLess(c["activities"].index("Beach towel"), c["activities"].index("Hiking boots"))

    def test_duration_drives_clothing_quantity(self):
        """文档规则：上衣 = ceil(duration/7)*5，另加 1-2 件正式。"""
        for days, tops in ((1, 5), (7, 5), (8, 10), (14, 10), (15, 15), (30, 25)):
            c = pg.generate_packing_checklist("cold", days, [])
            self.assertTrue(any(i.startswith(f"Tops x{tops} ") for i in c["clothing"]),
                            f"{days} 天应为 {tops} 件上衣：{c['clothing'][:2]}")
        c = pg.generate_packing_checklist("temperate", 3, "business")  # 单字符串也接受
        self.assertTrue(any("x1-2" in i and "ormal" in i for i in c["clothing"]))
        self.assertIn("Business attire", c["activities"])


class TestPreTrip(unittest.TestCase):
    def test_valid_future_date(self):
        future = (datetime.now() + timedelta(days=100)).strftime("%Y-%m-%d")
        cl = pg.generate_pre_trip_checklist("Spain", future)
        self.assertTrue(cl)
        self.assertEqual(cl[-1]["timeline"], "Day before departure")

    def test_bad_date_raises(self):
        """空/坏日期不再静默按'今天+30 天'——那会生成错误的倒排时间线。"""
        for bad in ("", "not-a-date", None, "2026-13-01", "2026/12/01", "20261201"):
            with self.assertRaises(ValueError, msg=f"应拒绝 {bad!r}"):
                pg.generate_pre_trip_checklist("Spain", bad)

    def test_past_date_raises(self):
        with self.assertRaises(ValueError):
            pg.generate_pre_trip_checklist("Spain", "2020-01-01")
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        with self.assertRaises(ValueError):
            pg.generate_pre_trip_checklist("Spain", yesterday + "T23:59:00+08:00")

    def test_tz_aware_and_datetime_inputs(self):
        """M4 回归：带时区的 ISO datetime 曾 parse 成功后相减 TypeError。"""
        d = date.today() + timedelta(days=100)
        variants = (
            d.isoformat() + "T10:00:00+08:00",
            d.isoformat() + "T10:00:00Z",
            d.isoformat() + " 10:00:00",
            datetime(d.year, d.month, d.day, 10, 0, tzinfo=timezone(timedelta(hours=8))),
            datetime(d.year, d.month, d.day, 10, 0),
            d,
        )
        expected = pg.generate_pre_trip_checklist("Spain", d.isoformat())
        for v in variants:
            self.assertEqual(pg.generate_pre_trip_checklist("Spain", v), expected, repr(v))
        self.assertEqual(len(expected), 6)

    def test_buckets_by_days_until(self):
        """时间桶阈值（纯日期数学）：≥90/60/30/14/7 天各一桶，Day before 恒有；今天出发也合法。"""
        expect = {
            100: ["3 months before", "2 months before", "1 month before",
                  "2 weeks before", "1 week before", "Day before departure"],
            90: ["3 months before", "2 months before", "1 month before",
                 "2 weeks before", "1 week before", "Day before departure"],
            89: ["2 months before", "1 month before", "2 weeks before",
                 "1 week before", "Day before departure"],
            45: ["1 month before", "2 weeks before", "1 week before", "Day before departure"],
            14: ["2 weeks before", "1 week before", "Day before departure"],
            10: ["1 week before", "Day before departure"],
            6: ["Day before departure"],
            0: ["Day before departure"],
        }
        for days, names in expect.items():
            dep = (date.today() + timedelta(days=days)).isoformat()
            cl = pg.generate_pre_trip_checklist("Japan", dep)
            self.assertEqual([b["timeline"] for b in cl], names, f"{days} 天")
            self.assertEqual([b["threshold_days"] for b in cl],
                             [t for t, n in pg.PRE_TRIP_BUCKETS if n in names])
            for b in cl:
                self.assertTrue(b["tasks"])
        # 国家进入签证/习俗文案；为空则用通用措辞，也能跑
        far = (date.today() + timedelta(days=100)).isoformat()
        cl = pg.generate_pre_trip_checklist("Japan", far)
        self.assertIn("Research visa requirements for Japan", cl[0]["tasks"])
        cl2 = pg.generate_pre_trip_checklist("", far)
        self.assertIn("Research visa requirements", cl2[0]["tasks"])
        self.assertNotIn("Research visa requirements for ", "\n".join(cl2[0]["tasks"]))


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
