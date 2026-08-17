#!/usr/bin/env python3
"""
Travel Plan Generator — 确定性计算库（预算分解 / 装备清单 / 出发前时间线）

设计边界：
- 逐日行程内容由执行 skill 的 agent 撰写（见 references/plan-generation.md §A）。
  本脚本不生成行程——历史版本曾有一个输出占位假日程的行程生成器，
  已删除且不得恢复，tests/test_plan_generator.py 有回归断言（含占位字符串扫描）。
- 缺失关键输入必须 raise ValueError，禁止静默使用默认值。静默默认（如"7 天、
  预算 0"）会生成看似完整实则错误的产出；错误信息本身写明下一步该问用户什么。
"""

import sys
from datetime import datetime, timedelta
from typing import Dict, Any, List


def calculate_budget_breakdown(total_budget: float, num_days: int,
                               accommodation_level: str = "mid-range",
                               currency: str = "",
                               reserve_rate: float = 0.15) -> Dict[str, Any]:
    """
    Generate budget breakdown by category.

    要求（缺一即 ValueError）：total_budget > 0、num_days > 0、currency 非空。
    预算是硬约束：先从总预算内扣出 reserve（默认 15%，可传 0.10-0.20），
    再把剩余部分按比例分类——分类合计 + reserve == 总预算，绝不超过用户报的数。
    历史 bug：曾把 reserve 加在分类满额之外，导致实际开销计划为预算的
    110-120%，突破硬约束。禁止复现。
    """
    if not isinstance(total_budget, (int, float)) or total_budget <= 0:
        raise ValueError(
            "预算缺失或为 0：先向用户确认预算数额、币种、是否含大交通（机票），"
            "再调用本函数。禁止用默认值代替（输入合同见 references/trip-info-fields.md）。")
    if not isinstance(num_days, int) or num_days <= 0:
        raise ValueError(
            "行程天数缺失或非正整数：由出发/返回日期推导天数后再调用；"
            "日期与用户口述天数矛盾时以日期为准并向用户确认。")
    if not currency or not str(currency).strip():
        raise ValueError(
            "币种缺失：预算必须带币种（CNY/USD/SGD/EUR…），先向用户确认。")
    if not isinstance(reserve_rate, (int, float)) or not (0.10 <= reserve_rate <= 0.20):
        raise ValueError(
            f"reserve_rate 越界: {reserve_rate!r}，应急预留须在总预算的 10-20% 之间"
            "（规则 4），默认 0.15。")

    # Default percentage allocations
    allocations = {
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

    if accommodation_level not in allocations:
        raise ValueError(
            f"未知的 accommodation_level: {accommodation_level!r}，"
            f"可选值：{sorted(allocations)}。不做静默回退。")

    allocation = allocations[accommodation_level]

    reserve_amount = round(total_budget * reserve_rate, 2)
    allocatable = total_budget - reserve_amount

    breakdown = {}
    for category, percentage in allocation.items():
        amount = allocatable * percentage
        breakdown[category] = {
            "total": round(amount, 2),
            "per_day": round(amount / num_days, 2),
            "percentage": percentage * 100
        }

    return {
        "total_budget": total_budget,
        "currency": str(currency).strip(),
        "duration_days": num_days,
        "breakdown": breakdown,
        "allocatable": round(allocatable, 2),
        "daily_average": round(allocatable / num_days, 2),
        "reserve": {
            "amount": reserve_amount,
            "rate": reserve_rate,
            "note": "应急预留，从总预算内先扣出（规则 4）：分类合计 + reserve = 总预算，"
                    "不突破用户报的预算这个硬约束"
        }
    }


def generate_packing_checklist(destination_climate: str, duration_days: int,
                               trip_activities: List[str]) -> Dict[str, List[str]]:
    """
    Generate packing checklist based on destination and activities.

    要求：destination_climate 非空（先 web search 查目的地当季气候，不要猜）、
    duration_days > 0。trip_activities 可为空列表。
    """
    if not destination_climate or not str(destination_climate).strip():
        raise ValueError(
            "目的地气候缺失：先查目的地当季气候（web search，查不到就问用户），"
            "再生成装备清单。不要猜一个气候。")
    if not isinstance(duration_days, int) or duration_days <= 0:
        raise ValueError("行程天数缺失或非正整数：由出发/返回日期推导后再调用。")

    checklist = {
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
        "clothing": [],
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
    if "tropical" in destination_climate.lower() or "warm" in destination_climate.lower():
        checklist["clothing"].extend([
            "Lightweight, breathable clothes",
            "Shorts and t-shirts",
            "Sundress/summer clothes",
            "Swimsuit",
            "Sun hat",
            "Sunglasses",
            "Sandals/flip-flops"
        ])
    elif "cold" in destination_climate.lower() or "winter" in destination_climate.lower():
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

    # Add activity-specific items
    activity_items = {
        "hiking": ["Hiking boots", "Backpack", "Water bottle", "Trail snacks"],
        "beach": ["Swimsuit", "Beach towel", "Snorkel gear", "Waterproof bag"],
        "formal": ["Dress clothes", "Dress shoes", "Nice accessories"],
        "adventure": ["Athletic wear", "Action camera", "First aid kit"],
        "business": ["Business attire", "Laptop", "Business cards", "Portfolio"]
    }

    for activity in trip_activities:
        activity_lower = activity.lower()
        for key, items in activity_items.items():
            if key in activity_lower:
                checklist["activities"].extend(items)

    # Remove duplicates
    for category in checklist:
        checklist[category] = list(set(checklist[category]))

    return checklist


def generate_pre_trip_checklist(destination_country: str, departure_date: str) -> List[Dict[str, Any]]:
    """
    Generate pre-trip preparation checklist with timeline.

    要求：departure_date 为有效 ISO 日期（YYYY-MM-DD）且不早于今天。
    无效/缺失不再静默按"今天+30 天"处理——那会生成一条错误的倒排时间线。
    """
    try:
        departure = datetime.fromisoformat(str(departure_date))
    except (ValueError, TypeError):
        raise ValueError(
            f"出发日期缺失或格式错误：{departure_date!r}（需 ISO 格式 YYYY-MM-DD）。"
            "先向用户确认出发日期，禁止用'今天+30 天'代替。")

    today = datetime.now()
    if departure.date() < today.date():
        raise ValueError(
            f"出发日期 {departure.date()} 已过——和用户确认日期是否写错（年份/月份）。")

    days_until = (departure - today).days

    checklist = []

    # 3 months before (90 days)
    if days_until >= 90:
        checklist.append({
            "timeline": "3 months before",
            "tasks": [
                "Research destination and create wish list",
                "Check passport expiration (needs 6+ months validity)",
                "Research visa requirements",
                "Set up travel alerts for flights",
                "Start saving/budgeting for trip"
            ]
        })

    # 2 months before (60 days)
    if days_until >= 60:
        checklist.append({
            "timeline": "2 months before",
            "tasks": [
                "Book flights",
                "Book accommodation",
                "Apply for visa if needed",
                "Purchase travel insurance",
                "Check vaccination requirements",
                "Research local customs and etiquette"
            ]
        })

    # 1 month before (30 days)
    if days_until >= 30:
        checklist.append({
            "timeline": "1 month before",
            "tasks": [
                "Book major activities and tours",
                "Notify bank of travel dates",
                "Set up international phone plan",
                "Make restaurant reservations",
                "Check weather forecasts",
                "Start gathering packing items"
            ]
        })

    # 2 weeks before
    if days_until >= 14:
        checklist.append({
            "timeline": "2 weeks before",
            "tasks": [
                "Confirm all reservations",
                "Print important documents",
                "Exchange some currency",
                "Refill prescriptions",
                "Arrange pet/plant care",
                "Hold mail delivery"
            ]
        })

    # 1 week before
    if days_until >= 7:
        checklist.append({
            "timeline": "1 week before",
            "tasks": [
                "Check in for flights",
                "Download offline maps",
                "Pack luggage",
                "Charge all devices",
                "Clean out refrigerator",
                "Set up home security"
            ]
        })

    # Day before
    checklist.append({
        "timeline": "Day before departure",
        "tasks": [
            "Re-check flight times",
            "Prepare carry-on essentials",
            "Take out trash",
            "Check weather at destination",
            "Get good rest",
            "Set multiple alarms"
        ]
    })

    return checklist


if __name__ == "__main__":
    print("plan_generator.py 是计算库，不直接生成行程（行程由 agent 按 "
          "references/plan-generation.md 撰写）。可用函数：")
    print("  calculate_budget_breakdown(total_budget, num_days, accommodation_level, currency)")
    print("  generate_packing_checklist(destination_climate, duration_days, trip_activities)")
    print("  generate_pre_trip_checklist(destination_country, departure_date)")
    print("调用示例见 references/plan-generation.md §B/§C/§E。缺关键输入会 ValueError——"
          "这是特性：回去向用户补齐输入，不要捏造默认值。")
    sys.exit(0)
