# Step 5: 完整产出生成

5 部分必须全部生成，**每一部分都要反映用户偏好**。

> 脚本函数对缺失输入直接 `ValueError`——这是特性（SKILL.md 规则 9）：回去向用户补齐输入，**不要 try/except 吞掉后编默认值**。

## A. 日程（Day-by-Day Itinerary）

每天结构：

```
Day N: {主题}
- Morning ({时间}): {活动}
- Late Morning ({时间}): {活动}
  - {景点 1}
  - {景点 2}
- Afternoon ({时间}): {午餐推荐 + 餐厅名}
- Afternoon ({时间}): {下午活动}
- Evening ({时间}): {晚餐推荐}
- Evening ({时间}): {夜间活动}

Transportation: {交通方式 + 时间 + 费用}
Estimated Cost: {总开支}
Notes: {预订提醒等}
```

**确保**：

- 地理就近分组（同一天的景点不要跨城）
- 时间留 buffer（每个时段 +30min 备用）
- 活动类型混合（不是 3 个博物馆连排）
- 餐厅按偏好筛（dietary + budget）
- 标 "**Book NOW**" 在热门项前
- 每个时段落到**具体名字与真实时刻**——禁止 "to be customized" / "待安排" 占位、禁止空日期、禁止"某本地餐厅"式泛称；查不到的事实标"**待核**"并说明缺口
- 第一天/最后一天按**抵达/离开时刻**打折（14:30 落地就没有上午行程）
- **硬约束逐条核对零违规**（已订航班/酒店时刻、locked 锁定项、用户明说的"必须/不能"）

## B. 预算分解（Budget Breakdown）

调用：

```python
import sys; sys.path.insert(0, 'scripts')   # 片段假定在 skill 根目录运行
from plan_generator import calculate_budget_breakdown

budget = calculate_budget_breakdown(
    total_budget=2500,
    num_days=7,
    accommodation_level="mid-range",
    currency="USD"   # 必填。预算 ≤0 / 天数 ≤0 / 币种缺失都会 ValueError → 回去问用户
)
# reserve 默认 15%（可传 reserve_rate=0.10~0.20）从总预算内先扣，分类只分剩余；
# 分类合计 + reserve == 总预算，代码精确到分校验——预算是硬约束，产出里必须展示 reserve

# 按目的地调占比：传 allocations（五类合计必须 = 1，否则 ValueError）
budget_tokyo = calculate_budget_breakdown(
    total_budget=2500, num_days=7, currency="USD",
    allocations={"accommodation": 0.30, "food": 0.30, "activities": 0.25,
                 "transportation": 0.10, "miscellaneous": 0.05},
)
```

默认分配：

| 类别           | 占比 | 备注                           |
| -------------- | ---- | ------------------------------ |
| Accommodation  | 35%  | 按 `accommodation_level` 调整  |
| Food           | 25%  | 按 `dietary_restrictions` 估算 |
| Activities     | 25%  | 含门票 / 导览                  |
| Transportation | 10%  | 含机场往返 + 当地              |
| Miscellaneous  | 5%   | Tips / 纪念品等小额杂项        |

> 占比作用于**扣除 reserve 后的可支配部分**（`allocatable`）；应急资金在 reserve 里，不在 Miscellaneous。

**调整原则**：

- 东京 / 巴黎 / 北欧：食 → 30%，住 → 30%
- 巴厘 / 越南 / 印尼：住 → 25%，食 → 20%
- 包含一日游 → Activities → 30%

## C. 装备清单（Packing Checklist）

调用：

```python
import sys; sys.path.insert(0, 'scripts')
from plan_generator import generate_packing_checklist

checklist = generate_packing_checklist(
    destination_climate="warm Mediterranean",
    duration_days=7,
    trip_activities=["sightseeing", "beach", "dining"]
)
```

输出 5 类，固定顺序、同样输入结果稳定（`essentials` / `clothing` / `toiletries` / `technology` / `activities`）：

```
ESSENTIALS:
- 护照 / 签证 / 保险 / 信用卡 / 药品 / 复印件 ...

CLOTHING (按季节 / 气候 + 天数):
- Tops x{n}（规则：ceil(duration / 7) * 5，每周洗一次）+ 正式/体面装 1-2 套
- 包含 swimsuit / 防晒 / 防雨 / 鞋

TOILETRIES / TECHNOLOGY:
- 洗漱与个护 / 充电器、转换器、充电宝、相机

ACTIVITIES (按 trip_activities):
- Day backpack / 水壶
- 活动专属：游泳 → beach towel；徒步 → 登山鞋
```

## D. 文化禁忌（Cultural Do's and Don'ts）

按目的地 web search + 套用 `cultural_etiquette.md` 模板。结构：

```
{COUNTRY} - Cultural Etiquette

DO'S:
✓ 用语 / 礼仪 (5-8 条)

DON'TS:
✗ 禁忌 / 雷区 (5-8 条)

DINING ETIQUETTE:
- 用餐时间 / 小费 / 礼仪

SAFETY TIPS:
- 当地骗局 / 安全区域
```

## E. 准备时间线（Pre-Trip Preparation Timeline）

调用：

```python
import sys; sys.path.insert(0, 'scripts')
from plan_generator import generate_pre_trip_checklist

prep_checklist = generate_pre_trip_checklist(
    destination_country="Spain",
    departure_date="2027-06-15"   # ISO 日期（带时刻/时区的 ISO 串也可）；缺失/格式错/已过期都 ValueError
)
```

按"距出发天数"输出最多 6 个时间点（每项带 `threshold_days`；距离不够的桶自动省略，出发前一天的桶永远在）：

- **3 months before**（≥90 天）：查目的地签证要求 / 护照有效期 / 定预算
- **2 months before**（≥60 天）：订机票 / 酒店 / 保险
- **1 month before**（≥30 天）：预订热门活动（Sagrada Familia 等）/ 通知银行 / 国际漫游
- **2 weeks before**（≥14 天）：确认 reservations / 兑换货币 / 准备装备清单
- **1 week before**（≥7 天）：值机 / 装行李 / 下载离线地图
- **Day before departure**：检查行程 / 准备随身行李 / 多重闹钟

## 产出自查（Step 6，交付前必跑）

逐项过，过不了就修，修不了就在产出里显式标出：

- [ ] 交通/车程/船程时长已用搜索核验，或明确标"待核"（规则 7，禁凭空估算）
- [ ] 每个景点/餐厅在到访时段**营业**（周休 / 节假日 / 斋月 / 淡季关闭查过）
- [ ] 分类合计 + reserve = 总预算（reserve 从预算内扣，规则 4），绝不超支
- [ ] 日密度符合用户 pace；无跨城折返；D1/最后一天按抵离时刻打折
- [ ] 硬约束零违规；`locked` 锁定项原样保留（规则 10）
- [ ] 无 "to be customized" / 空日期 / "某本地餐厅" 式占位
- [ ] 每部分都能指出至少一处"因为你的偏好所以这样排"的痕迹（规则 2）

## 弹性标记（生成时预埋，临场重排时兑现）

日程里的每个块，生成时就标注它的可弹性等级——出问题时（坏天气/延误/体力不支）**只重排受影响的那一天**，而不是整包重做：

- `[锚定]`——预订过/时刻绑定（航班、订好的餐厅、有票的展）：重排时**一字不动**，其余块围绕它调
- `[可跳过]`——砍掉不伤主线的（第二个博物馆、顺路小景点）：时间不够先砍它
- `[可换→X]`——给出室内/室外备选（雨天：户外市集 → 换旁边的美术馆）：写明换成什么，不要只写"可换"
- **晚砍线**——每天标一个"最晚几点必须收尾"的时间点（赶日落/末班车/晚餐预订），重排时它是硬边界

标记是可选的轻量语法，不强制每块都标；但**多日行程每天至少标出锚定项和晚砍线**——没有它们，临场重排只能靠猜。
