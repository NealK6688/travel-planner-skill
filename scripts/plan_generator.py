#!/usr/bin/env python3
"""
Travel Plan Generator — 确定性计算库（预算分解 / 装备清单 / 出发前时间线）

设计边界：
- 逐日行程内容由执行 skill 的 agent 撰写（见 references/plan-generation.md §A）。
  本脚本不生成行程——历史版本曾有一个输出占位假日程的行程生成器，
  已删除且不得恢复，tests/test_plan_generator.py 有回归断言（含占位字符串扫描）。
- 缺失关键输入必须 raise ValueError，禁止静默使用默认值。静默默认（如"7 天、
  预算 0"）会生成看似完整实则错误的产出；错误信息本身写明下一步该问用户什么。
- 输出确定性：同样输入在任何进程 / 任何 PYTHONHASHSEED 下产出完全相同（不用 set 去重）。
"""

import math
import re
import sys
from datetime import date
from typing import Any, Dict, List, Optional

# 预算五大类（键与顺序固定；自定义 allocations 必须恰好提供这五个键）
BUDGET_CATEGORIES = ("accommodation", "food", "activities", "transportation", "miscellaneous")

# 三个预设档（按 accommodation_level 选择）；按目的地微调请传 allocations
PRESET_ALLOCATIONS = {
    "budget": {
        "accommodation": 0.40,
        "food": 0.25,
        "activities": 0.20,
        "transportation": 0.10,
        "miscellaneous": 0.05
    },
    "mid-range": {
        "accommodation": 0.35,
        "food": 0.25,
        "activities": 0.25,
        "transportation": 0.10,
        "miscellaneous": 0.05
    },
    "luxury": {
        "accommodation": 0.45,
        "food": 0.20,
        "activities": 0.20,
        "transportation": 0.10,
        "miscellaneous": 0.05
    }
}

ALLOCATION_TOLERANCE = 1e-6


def _is_number(x: Any) -> bool:
    """int/float 且有限；bool 虽是 int 子类但一律拒绝（True 当 1 用是隐蔽错误）。"""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _validate_allocations(allocations: Any) -> Dict[str, float]:
    """校验自定义占比：dict、键恰好五个、每项 ≥0、合计 1.0（误差 ≤1e-6）。"""
    if not isinstance(allocations, dict):
        raise ValueError(
            f"allocations 必须是 dict（键：{', '.join(BUDGET_CATEGORIES)}），"
            f"实际是 {type(allocations).__name__}。")
    missing = [k for k in BUDGET_CATEGORIES if k not in allocations]
    extra = sorted(str(k) for k in allocations if k not in BUDGET_CATEGORIES)
    if missing or extra:
        raise ValueError(
            f"allocations 的键必须恰好是 {list(BUDGET_CATEGORIES)}："
            f"缺少 {missing}，多余 {extra}。")
    for k in BUDGET_CATEGORIES:
        v = allocations[k]
        if not _is_number(v) or v < 0:
            raise ValueError(f"allocations[{k!r}] 必须是 ≥0 的数字（占比，如 0.30），实际 {v!r}。")
    total = sum(allocations[k] for k in BUDGET_CATEGORIES)
    if abs(total - 1.0) > ALLOCATION_TOLERANCE:
        raise ValueError(
            f"allocations 占比合计必须为 1.0（误差 ≤{ALLOCATION_TOLERANCE}），实际 {total:.6f}。"
            "调某一类时请同步减另一类，保证总和不变。")
    return {k: float(allocations[k]) for k in BUDGET_CATEGORIES}


def calculate_budget_breakdown(total_budget: float, num_days: int,
                               accommodation_level: str = "mid-range",
                               currency: str = "",
                               reserve_rate: float = 0.15,
                               allocations: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """
    Generate budget breakdown by category.

    要求（缺一即 ValueError）：total_budget > 0（精确到分，bool 不算数字）、
    num_days 为正整数、currency 非空、reserve_rate 在 0.10-0.20、
    accommodation_level ∈ {budget, mid-range, luxury}。
    allocations（可选）：按目的地微调占比时传入，dict 且键恰好为
    accommodation / food / activities / transportation / miscellaneous，每项 ≥0，
    合计 1.0（误差 ≤1e-6）；不合规直接 ValueError，不做静默修正。传了 allocations
    就用它替代预设档的占比（accommodation_level 仍需合法，仅作记录）。

    预算是硬约束：先从总预算内扣出 reserve（默认 15%，可传 0.10-0.20），
    再把剩余部分按比例分类——分类合计 + reserve == 总预算，绝不超过用户报的数。
    历史 bug：曾把 reserve 加在分类满额之外，导致实际开销计划为预算的
    110-120%，突破硬约束。禁止复现。

    取整规则（全部以"分"为单位做整数运算，逐项四舍五入到 0.01）：
    各类四舍五入后的余数（±几分）归入占比最大的那一类（并列取
    accommodation → food → activities → transportation → miscellaneous 中靠前者），
    因此 sum(breakdown[*].total) + reserve.amount == total_budget **精确到分**；
    函数末尾有显式校验，不成立即抛 RuntimeError。per_day / daily_average 是按天
    均摊的展示值，各自四舍五入，不参与该等式。
    """
    if not _is_number(total_budget) or total_budget <= 0:
        raise ValueError(
            "预算缺失或为 0：先向用户确认预算数额、币种、是否含大交通（机票），"
            "再调用本函数。禁止用默认值代替（输入合同见 references/trip-info-fields.md）。")
    total_cents = int(round(total_budget * 100))
    if total_cents <= 0 or abs(total_budget * 100 - total_cents) > 1e-6:
        raise ValueError(
            f"预算 {total_budget!r} 精度超过 0.01：预算按分计算，请与用户确认后取整到分再调用。")
    if not isinstance(num_days, int) or isinstance(num_days, bool) or num_days <= 0:
        raise ValueError(
            "行程天数缺失或非正整数：由出发/返回日期推导天数后再调用；"
            "日期与用户口述天数矛盾时以日期为准并向用户确认。")
    if not currency or not str(currency).strip():
        raise ValueError(
            "币种缺失：预算必须带币种（CNY/USD/SGD/EUR…），先向用户确认。")
    if not _is_number(reserve_rate) or not (0.10 <= reserve_rate <= 0.20):
        raise ValueError(
            f"reserve_rate 越界: {reserve_rate!r}，应急预留须在总预算的 10-20% 之间"
            "（规则 4），默认 0.15。")
    if accommodation_level not in PRESET_ALLOCATIONS:
        raise ValueError(
            f"未知的 accommodation_level: {accommodation_level!r}，"
            f"可选值：{sorted(PRESET_ALLOCATIONS)}。不做静默回退。")

    if allocations is None:
        allocation = dict(PRESET_ALLOCATIONS[accommodation_level])
        allocation_source = f"preset:{accommodation_level}"
    else:
        allocation = _validate_allocations(allocations)
        allocation_source = "custom"

    # 全程整数"分"运算，杜绝浮点累加误差
    reserve_cents = int(round(total_cents * reserve_rate))
    allocatable_cents = total_cents - reserve_cents
    cents = {k: int(round(allocatable_cents * allocation[k])) for k in BUDGET_CATEGORIES}
    remainder = allocatable_cents - sum(cents.values())
    absorber = max(BUDGET_CATEGORIES, key=lambda k: allocation[k])  # 并列 → 顺序靠前者
    cents[absorber] += remainder

    if any(v < 0 for v in cents.values()) or sum(cents.values()) + reserve_cents != total_cents:
        raise RuntimeError(
            "内部校验失败：分类合计 + reserve ≠ 总预算"
            f"（{sum(cents.values())} + {reserve_cents} ≠ {total_cents} 分）。这是 bug，请报告。")

    breakdown = {}
    for category in BUDGET_CATEGORIES:
        amount = cents[category] / 100
        breakdown[category] = {
            "total": amount,
            "per_day": round(amount / num_days, 2),
            "percentage": round(allocation[category] * 100, 4)
        }

    return {
        "total_budget": total_budget,
        "currency": str(currency).strip(),
        "duration_days": num_days,
        "accommodation_level": accommodation_level,
        "allocation_source": allocation_source,
        "breakdown": breakdown,
        "allocatable": allocatable_cents / 100,
        "daily_average": round(allocatable_cents / 100 / num_days, 2),
        "reserve": {
            "amount": reserve_cents / 100,
            "rate": reserve_rate,
            "note": "应急预留，从总预算内先扣出（规则 4）：分类合计 + reserve = 总预算，"
                    "不突破用户报的预算这个硬约束"
        },
        "rounding": {
            "remainder_to": absorber,
            "amount": remainder / 100,
            "note": "各类四舍五入到分后的余数归入占比最大的一类，保证合计精确等于总预算"
        }
    }


def _dedupe_keep_order(items: List[str]) -> List[str]:
    """去重且保持首次出现顺序（不用 set：set 的迭代顺序随 PYTHONHASHSEED 变化）。"""
    return list(dict.fromkeys(items))


def generate_packing_checklist(destination_climate: str, duration_days: int,
                               trip_activities: List[str]) -> Dict[str, List[str]]:
    """
    Generate packing checklist based on destination and activities.

    要求：destination_climate 非空（先 web search 查目的地当季气候，不要猜）、
    duration_days 为正整数。trip_activities 可为空列表（传单个字符串也接受）。

    输出固定 5 类（键与顺序固定）：essentials / clothing / toiletries / technology /
    activities。每类内去重并保持插入顺序，两次调用、不同进程输出完全一致。

    衣物数量规则（plan-generation.md §C）：上衣 = ceil(duration_days / 7) * 5 件
    （按周换洗），另加 1-2 件正式/体面装——写在 clothing 的前两行，其后是按气候
    关键词（tropical/warm → 热带；cold/winter → 寒冷；其余 → 温带）追加的衣物。
    activities 按 trip_activities 中出现的关键词（hiking/beach/formal/adventure/business）
    追加专属装备。
    """
    if not destination_climate or not str(destination_climate).strip():
        raise ValueError(
            "目的地气候缺失：先查目的地当季气候（web search，查不到就问用户），"
            "再生成装备清单。不要猜一个气候。")
    if not isinstance(duration_days, int) or isinstance(duration_days, bool) or duration_days <= 0:
        raise ValueError("行程天数缺失或非正整数：由出发/返回日期推导后再调用。")
    if trip_activities is None:
        trip_activities = []
    elif isinstance(trip_activities, str):
        trip_activities = [trip_activities]

    weeks = math.ceil(duration_days / 7)
    tops = weeks * 5

    checklist: Dict[str, List[str]] = {
        "essentials": [
            "Passport",
            "Visa (if required)",
            "Travel insurance documents",
            "Flight tickets/boarding passes",
            "Hotel confirmations",
            "Credit/debit cards",
            "Local currency",
            "Phone and charger",
            "Adapter/converter (if needed)",
            "Medications (prescription and basic)",
            "Copies of important documents"
        ],
        "clothing": [
            f"Tops x{tops} (rule: ceil({duration_days} days / 7) * 5 = {weeks} week(s) * 5; laundry weekly)",
            "Formal/dressy outfits x1-2",
        ],
        "toiletries": [
            "Toothbrush and toothpaste",
            "Shampoo and soap",
            "Deodorant",
            "Sunscreen",
            "Any personal care items"
        ],
        "technology": [
            "Phone charger",
            "Power bank",
            "Camera (if bringing)",
            "Headphones",
            "Laptop/tablet (if needed)"
        ],
        "activities": []
    }

    # Add climate-appropriate clothing
    climate = str(destination_climate).lower()
    if "tropical" in climate or "warm" in climate:
        checklist["clothing"].extend([
            "Lightweight, breathable clothes",
            "Shorts and t-shirts",
            "Sundress/summer clothes",
            "Swimsuit",
            "Sun hat",
            "Sunglasses",
            "Sandals/flip-flops"
        ])
    elif "cold" in climate or "winter" in climate:
        checklist["clothing"].extend([
            "Warm jacket/coat",
            "Sweaters/hoodies",
            "Long pants",
            "Thermal underwear",
            "Warm socks",
            "Gloves and scarf",
            "Winter boots"
        ])
    else:  # Moderate/temperate
        checklist["clothing"].extend([
            "Mix of light and warm layers",
            "T-shirts and long-sleeve shirts",
            "Pants and shorts",
            "Light jacket",
            "Comfortable walking shoes",
            "Sneakers"
        ])

    # Add activity-specific items（关键词顺序固定，输出顺序随之固定）
    activity_items = [
        ("hiking", ["Hiking boots", "Backpack", "Water bottle", "Trail snacks"]),
        ("beach", ["Swimsuit", "Beach towel", "Snorkel gear", "Waterproof bag"]),
        ("formal", ["Dress clothes", "Dress shoes", "Nice accessories"]),
        ("adventure", ["Athletic wear", "Action camera", "First aid kit"]),
        ("business", ["Business attire", "Laptop", "Business cards", "Portfolio"]),
    ]

    for activity in trip_activities:
        activity_lower = str(activity).lower()
        for key, items in activity_items:
            if key in activity_lower:
                checklist["activities"].extend(items)

    # Remove duplicates（保持顺序）
    for category in checklist:
        checklist[category] = _dedupe_keep_order(checklist[category])

    return checklist


# 出发前时间桶：(days_until 下限阈值, 名称)。days_until ≥ 阈值即包含；最后一桶恒包含。
PRE_TRIP_BUCKETS = (
    (90, "3 months before"),
    (60, "2 months before"),
    (30, "1 month before"),
    (14, "2 weeks before"),
    (7, "1 week before"),
    (0, "Day before departure"),
)

_ISO_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def generate_pre_trip_checklist(destination_country: str, departure_date: str) -> List[Dict[str, Any]]:
    """
    Generate pre-trip preparation checklist with timeline.

    departure_date：ISO 日期 `YYYY-MM-DD`；也接受 ISO datetime（含时间、时区后缀如
    `2026-12-01T10:00:00+08:00` / `...Z`）以及 date/datetime 对象——一律只取前 10 个
    字符的日期部分（忽略时间与时区），用 date.fromisoformat 解析，再与 date.today()
    （本机本地日期）做纯日期减法得 days_until。缺失 / 格式错 / 早于今天 → ValueError，
    不再静默按"今天+30 天"处理——那会生成一条错误的倒排时间线。

    时间桶（days_until ≥ 阈值即输出该桶，按时间倒序；最后一桶恒为 Day before departure）：
      ≥90 → "3 months before"
      ≥60 → "2 months before"
      ≥30 → "1 month before"
      ≥14 → "2 weeks before"
      ≥7  → "1 week before"
      ≥0  → "Day before departure"（总是）
    每桶输出 {"timeline", "threshold_days", "tasks"}。

    destination_country：仅用于签证/习俗类任务的文案（可为空，为空则用通用措辞）。
    """
    if departure_date is None or not str(departure_date).strip():
        raise ValueError(
            f"出发日期缺失或格式错误：{departure_date!r}（需 ISO 格式 YYYY-MM-DD）。"
            "先向用户确认出发日期，禁止用'今天+30 天'代替。")
    raw = str(departure_date).strip()[:10]
    if not _ISO_DATE_PREFIX.match(raw):
        raise ValueError(
            f"出发日期缺失或格式错误：{departure_date!r}（需 ISO 格式 YYYY-MM-DD，"
            "可带时间/时区后缀）。先向用户确认出发日期，禁止用'今天+30 天'代替。")
    try:
        departure = date.fromisoformat(raw)
    except ValueError:
        raise ValueError(
            f"出发日期不是有效日期：{departure_date!r}（月/日越界？）。先向用户确认。")

    today = date.today()
    if departure < today:
        raise ValueError(
            f"出发日期 {departure.isoformat()} 已过——和用户确认日期是否写错（年份/月份）。")

    days_until = (departure - today).days

    country = str(destination_country).strip() if destination_country else ""
    for_country = f" for {country}" if country else ""

    tasks_by_bucket = {
        "3 months before": [
            "Research destination and create wish list",
            "Check passport expiration (needs 6+ months validity)",
            f"Research visa requirements{for_country}",
            "Set up travel alerts for flights",
            "Start saving/budgeting for trip"
        ],
        "2 months before": [
            "Book flights",
            "Book accommodation",
            "Apply for visa if needed",
            "Purchase travel insurance",
            f"Check vaccination requirements{for_country}",
            f"Research local customs and etiquette{for_country}"
        ],
        "1 month before": [
            "Book major activities and tours",
            "Notify bank of travel dates",
            "Set up international phone plan",
            "Make restaurant reservations",
            "Check weather forecasts",
            "Start gathering packing items"
        ],
        "2 weeks before": [
            "Confirm all reservations",
            "Print important documents",
            "Exchange some currency",
            "Refill prescriptions",
            "Arrange pet/plant care",
            "Hold mail delivery"
        ],
        "1 week before": [
            "Check in for flights",
            "Download offline maps",
            "Pack luggage",
            "Charge all devices",
            "Clean out refrigerator",
            "Set up home security"
        ],
        "Day before departure": [
            "Re-check flight times",
            "Prepare carry-on essentials",
            "Take out trash",
            "Check weather at destination",
            "Get good rest",
            "Set multiple alarms"
        ],
    }

    checklist = []
    for threshold, timeline in PRE_TRIP_BUCKETS:
        if days_until >= threshold:
            checklist.append({
                "timeline": timeline,
                "threshold_days": threshold,
                "tasks": list(tasks_by_bucket[timeline]),
            })
    return checklist


if __name__ == "__main__":
    print("plan_generator.py 是计算库，不直接生成行程（行程由 agent 按 "
          "references/plan-generation.md 撰写）。可用函数：")
    print("  calculate_budget_breakdown(total_budget, num_days, accommodation_level, currency,"
          " reserve_rate=0.15, allocations=None)")
    print("  generate_packing_checklist(destination_climate, duration_days, trip_activities)")
    print("  generate_pre_trip_checklist(destination_country, departure_date)")
    print("调用示例见 references/plan-generation.md §B/§C/§E。缺关键输入会 ValueError——"
          "这是特性：回去向用户补齐输入，不要捏造默认值。")
    sys.exit(0)
