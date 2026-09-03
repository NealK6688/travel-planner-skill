# 行程必要信息收集（输入合同）

每次创建新行程时核对。原则：**先从用户消息和已有偏好提取，只对缺失的"决策性字段"追问，一轮最多 3 个问题**。缺口多于 3 个时，挑最影响路线/预算/可行性的 3 个先问，其余在产出里显式标"待定"，不许静默编数（SKILL.md 规则 9）。

## 必备字段（缺了行程不可行）

1. **Destination**：城市 / 国家
2. **Origin 出发地**：从哪出发（决定大交通方式、时差、抵达时间是否现实）
3. **Dates + 时刻**：出发日 & 返程日，**含抵达时刻和离开时刻**（至少精确到上午/下午/晚上；有航班给准点）。第一天和最后一天算不算完整游玩日，全看这两个时刻
   - **天数由日期推导，不再单独问**。用户同时给了天数且与日期矛盾 → **以日期为准，并当面向用户确认**，不要静默取其一
4. **Travelers 人数**：本次实际出行人数（数字；不从"同伴类型"偏好推断）
5. **Budget 三件套**：数额 + **币种** + **是否含大交通**（国际/城际机票）。缺任何一件，预算分解无意义——`calculate_budget_breakdown` 对缺失输入直接报错
6. **Purpose**：vacation / business / 周年纪念 / etc.

## 硬约束 vs 软偏好（分开记，处理方式不同）

- **硬约束**（违反 = 行程作废）：已出票的航班、已付款的酒店/活动、不可动的日期、用户明说"必须去 / 绝对不"的项 → 记入 trip 的 `hard_constraints`；**已确认/已预订的**用 `python3 scripts/travel_db.py lock <trip_id> "<内容>"` 锁定（规则 10）
- **软偏好**（可取舍）：兴趣倾向、想去但可替换的景点 → 正常进规划，冲突时可调整并说明理由
- **本次要求永远覆盖长期偏好**：用户这次说的话优先于偏好库里的旧记录

## 自动从偏好填充（不要重复问）

- `accommodation.type`：从 `preferences.accommodation_preference` 选最匹配
- `activities`：从 `preferences.interests` 抽相关项
- `climate`：web search 查目的地当季气候（查不到 → 标"待核"，不猜）

## `add_trip` 调用示例

命令行（推荐，任何 agent 都能复制执行；在 skill 根目录）：

```bash
python3 scripts/travel_db.py add_trip --file trip.json --status current   # 打印 trip_id
python3 scripts/travel_db.py lock <trip_id> "6/18 晚 Camp Nou 球赛门票已出，不可改期"
```

Python（等价；片段假定在 skill 根目录运行）：

```python
import sys; sys.path.insert(0, 'scripts')
from travel_db import add_trip, lock_item

trip = {
    "destination": {
        "city": "Barcelona",
        "country": "Spain",
        "region": "Catalonia"
    },
    "origin": "Singapore",
    "departure_date": "2027-06-15",
    "arrival_time": "2027-06-15 14:30",     # 落地时刻 → D1 只有半天
    "return_date": "2027-06-22",
    "departure_time": "2027-06-22 10:05",   # 起飞时刻 → 最后一天基本没行程
    "duration_days": 7,                      # 由日期推导，不是独立问的
    "budget": {
        "total": 2500,
        "currency": "USD",
        "includes_major_transport": False    # 机票另算
    },
    "purpose": "vacation",
    "travelers": 2,
    "climate": "warm Mediterranean",
    "activities": ["sightseeing", "food tours", "beach", "architecture"],
    "accommodation": {
        "type": "boutique hotel",
        "location": "Gothic Quarter"
    },
    "hard_constraints": [
        "6/18 晚 Camp Nou 球赛已购票，当天行程围绕它排"
    ],
    "must_see": ["Sagrada Familia", "Park Güell", "Casa Batlló"]
}

trip_id = add_trip(trip, status="current")
# 已出票/已付款的安排立即锁定（此后局部修改不得动它）：
lock_item(trip_id, "6/18 晚 Camp Nou 球赛门票已出，不可改期")
```
