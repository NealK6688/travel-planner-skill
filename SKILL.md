---
name: travel-planner
description: >
  Load when user plans a trip — 旅游攻略 / 行程规划 / 目的地建议 / 预算管理 / "去 X 几天" / "怎么玩".
  Reflects user's saved preferences (饮食 / 住宿 / 作息 / 兴趣), generates day-by-day itinerary
  with budget, packing list, cultural notes, and an optional polished mobile HTML single-page.
  Also load for quick modes: "附近有 2 小时怎么打发" / "在 X 只待一天怎么安排" /
  "错过火车了 / 下雨了，帮我重排今天". Do NOT load for: 签证办理 / 机票预订 / 单店餐厅评价 / 实时航班查询.
---

# travel-planner — 个性化旅游规划

> **本 skill 面向任意 agent / LLM（含非 SOTA 模型），自包含、不依赖任何特定宿主文件。**
> 命令均可直接复制执行；工具/环境不可用时按各处「降级」继续，**不要因缺某项而罢工**。
> 所有命令假定当前目录 = 本 skill 根目录；否则把 `scripts/` 换成脚本实际路径。
> 文档里的 Python 片段同样假定在 skill 根目录运行，且都以 `import sys; sys.path.insert(0, 'scripts')` 开头——不加这一行会 `ModuleNotFoundError`。

## 核心判断

**旅游规划的核心不是"给信息"，而是"反映个人偏好"**。通用 LLM 能给标准攻略，本 skill 区别在于：

- **跨会话偏好**：饮食 / 住宿 / 节奏 / 同伴 / 兴趣存本地数据库，每次自动应用
- **约束优先**：硬约束（已订航班酒店 / 不可动日期）零违规；已锁定的安排在任何修改中原样保留
- **完整产出**：日行程 + 预算分解 + 装备清单 + 文化禁忌 + 准备时间线（不是单一信息）
- **可选精致交付**：移动端 HTML 单页（骨架方法论见 `references/html-delivery.md`）

## 模块边界（副作用隔离）

本 skill 分两层，**核心层零外部副作用**：

- **核心层（规划 + 生成 HTML）**：偏好、研究、行程、生成本地 HTML。全部**只读记忆 + 写本地文件**，不联网发布、不外传。`travel_db.py` / `plan_generator.py` / `make_map.py` / 生成 HTML 都属于这层。**只想要规划和本地攻略，用这层就够，无需任何凭据。**
- **发布层（可选，需显式触发）**：`deliver.py --publish` / `build_feishu_doc.py` 才会上传到飞书等外部平台。**默认不触发**——不加 `--publish` 一律只本地交付。发布层单独需要飞书凭据，且只把白名单环境变量传给发布器、只从可信位置加载。
- **心智**：规划和生成 HTML 是安全的本地行为，随便用；**"发出去"是一个需要用户明确说"发"的独立动作**，不会悄悄发生。

## 关键规则

- **规则 0：先主动调用你宿主的记忆工具查用户旅行偏好，再开始收集（最小化读取）。** 你（执行本 skill 的 agent）通常有一套读取用户长期记忆的能力——**开始问任何偏好之前，先主动查用户已知的旅行偏好**，但**只查以下非敏感类别**：饮食口味/忌口、住宿类型、出行节奏、作息、兴趣、去过的地方。
  - 用你宿主环境提供的记忆工具，例如：HappyClaw 用 `workspace_memory_search`（关键词如"旅行/饮食/住宿/作息"）或读工作区 `CLAUDE.md`；Claude Code 读 `CLAUDE.md` 记忆；其他平台用你自己的 memory / 用户档案工具。**用哪个由你的运行环境决定，skill 不限定**。
  - **⛔ 敏感类别不主动扒**：健康状况、无障碍需求、过敏（医疗性）、同行人的身份/关系/性别、宗教等——**不要主动去记忆里搜这些**。它们只在**用户本次对话主动提及**时才纳入本次规划，且**不写入长期偏好库**（除非用户明确要求记住）。
  - 查到的（非敏感）偏好用 `python3 scripts/travel_db.py save_preferences --file prefs.json`（JSON 对象；也可从 stdin 读）预填，**只对仍缺失的字段提问，不要重复问已有的**。
  - **非破坏**：记忆里的偏好只用于预填空缺；用户本次明确说的话优先级最高，绝不用旧记忆覆盖。
  - **数据最小化**：`preferences.json` 是明文本地存储。只存做行程规划**必需**的偏好；不要把健康/医疗/关系等敏感信息落盘到偏好库。
  - **降级**：你的宿主没有任何记忆工具 → 跳过本步，走规则 1 正常询问。不要假设记忆存在某个固定文件路径。
- **规则 1：渐进式收集，先交付后沉淀。** 第一次先跑 `python3 scripts/travel_db.py is_initialized`。无偏好 → 按规则 0 预填后**不做问卷**，只对真正改变方案的缺口追问，**一轮最多 3 个问题**（见 `references/preference-fields.md`）；先交付行程，用户认可后再问"要不要记住 X"。有偏好 → 直接核对行程必要信息（输入合同见 `references/trip-info-fields.md`，含抵离时刻/出发地/人数/币种/硬约束），同样一轮 ≤3 问。
- **规则 2：偏好反映在每个产出里。** 不是"我知道你的忌口"然后给标准餐厅 —— 是**按 preferences.json 的忌口与住宿类型实际过滤**（偏好值以 preferences.json 为准，不要凭印象假设某用户是什么风格）。每个 bullet 都要贴用户偏好。
- **规则 3：日程要现实。** 不要每天 7-8 个景点。按用户 pace 偏好（relaxed / moderate / packed）控制密度；地理就近分组；加 buffer 时间。
- **规则 4：应急预留从预算内扣。** 先从总预算留出 10-20%（默认 15%）reserve，分类只分剩余——分类合计 + reserve = 用户报的总预算，`plan_generator.py` 精确到分校验这个等式。按目的地调占比用 `allocations` 参数传五类占比（合计 = 1），不要手改结果。突发开支必有，但预算是硬约束，总承诺绝不超过它。
- **规则 5：可预订项突出标 "Book NOW"。** 热门景点/米其林/热门活动会售罄，准备时间线要前置。
- **规则 6：文化禁忌按目的地查。** 模板见 `references/cultural_etiquette.md`（dining / dressing / greeting / safety，国家特定）。
- **规则 7：交通/车程时间必须核验，禁凭空估算。** 模型对驾驶/船程/转场时间系统性乐观 30-50%。任何"X 到 Y 需 N 小时"必须用搜索工具核实真实数据（或明确标"待核"），**排错车程会毁掉一整天行程**。**降级**：无搜索工具 → 所有时长标"待用户核实"，不要填一个假数。
- **规则 7b：写进攻略的链接必须当场核实，禁止凭记忆写 URL。** 模型会"想起"一个看似合理但不存在的官网/预订页（幻觉的高发区，且用户会真的去点）。硬规则：① **官网/具体页面链接**——生成时用搜索或抓取工具确认可达且是本主体的页面，确认不了就**不写这个链接**，改给搜索入口 ② **预订/比价入口**——用 `scripts/add_booking_links.py` 由脚本按查询参数构造（携程/Booking/Airbnb 搜索页，构造即有效），不要手写深链 ③ 官方渠道（签证/门票/税费）必须写完整官方域名并核对拼写，**不确定就不写**，宁可让用户自己搜。**降级**：无搜索/抓取工具 → 只给搜索入口和机构名，**一条具体 URL 都不要编**，并在产出里标"链接待用户核实"。
- **规则 8：做 HTML 严守"骨架复用、皮肤重做"。** 用户要"好看/发同行/单页/精美文档"时走 Step 8（`references/html-delivery.md`）。**这是本 skill 内化的硬约束（不依赖任何外部规范）**：可复用的是**结构**（信息架构 / 一屏一天 / 约束时间轴手法 / 地点色系统的用法 / 配色推导方法）；**必须每个目的地重做的是视觉皮肤**（具体配色、母题、图标）。范例在 `references/examples/`，**只读它学骨架，严禁照抄它的配色与母题**——照抄不同目的地=千篇一律套模板，是本 skill 明令禁止的头号反模式。
- **规则 9：缺关键输入 = 追问或显式标"待定"，禁止编默认值。** 天数、预算数额、币种、是否含大交通、抵达/离开时刻是决策性输入：缺了就问（受一轮 ≤3 问约束），问不到就在产出里显式标"待定"。脚本对缺失输入直接 `ValueError`（预算/装备/时间线三个函数都会）——**报错是特性**：宁可停下来问，不可默默按"7 天 / 预算 0"生成看似完整的假产出。
- **规则 10：修改走"锁定 + 局部重排"。** 用户确认或已预订的安排，立即 `python3 scripts/travel_db.py lock <trip_id> "<内容>"` 锁定。之后任何修改请求：① 先 `locked <trip_id>` 读锁定清单 ② **只重排未锁定部分，锁定项一字不动** ③ 回复说明改了什么、为什么、连带影响（如换景点导致当天交通变化）。数据层兜底：`update_trip()` 拒绝覆盖 `locked` 字段，解锁只能显式 `unlock`。
- **规则 11：核实工作设预算上限，耗尽即带标交付。** 需要大量搜索核实时（多城市、并行子任务），给每个核实任务设明确的搜索次数上限（主流程 ~20 次；派出去的每个子任务在其指令里写死 ≤8 次——**无上限的调研任务会挂死并烧钱**）。预算耗尽 → **对未核实项显式标"待核实"后照常交付**，不要为凑齐核实无限挖下去。这与规则 7/7b 的降级路径同构：诚实的"待核"标记优于迟到的完美。

## Gotchas

- ❌ 用户已有偏好还再问一遍 → 先 `travel_db.py is_initialized`，直接读库
- ❌ 缺预算/天数/币种仍继续算 → 脚本会 `ValueError`：回去问用户（规则 9），**不要 try/except 吞掉后编个数**
- ❌ 用户说"改一下第 N 天"就整包重新生成 → 先 `travel_db.py locked <trip_id>`，只动未锁部分（规则 10）
- ❌ 按"通用攻略"组织行程 → 必须按用户作息（**示例**：某用户是夜猫子就不排早 8 点出发；实际以该用户 preferences.json 的 pace/作息为准，别套用示例）
- ⚠️ 目的地**当前**信息（签证/安全/节庆/物价）用搜索工具查，模型知识可能过期
- ⚠️ 预算默认 35/25/25/10/5（住宿/食/活动/交通/其它）→ 按目的地调（东京食贵→食30%住30%；东南亚→住25%食20%；含一日游→活动30%），调法 = 给 `calculate_budget_breakdown` 传 `allocations={...}`（五类合计 1）
- ⚠️ HTML **多块**发布用 `python3 scripts/build_feishu_doc.py`，别用单页发布器（单页发布器 index 固定会让多块倒序）；`deliver.py --publish` 会自动选：单页优先单页发布器，没有就把单页当 1 块走多块发布器
- ⚠️ `python3 scripts/make_map.py` **前先跑** `python3 scripts/fetch_coastline.py --bbox <s,w,n,e>` 取地理数据（缺文件会报错并给出命令）；内陆目的地 `fetch_coastline.py --skip-osm` + `make_map.py --no-coast`，或跳过地图。数据层（坐标/面板/航段/配色）按目的地换：改 `make_map.py` 顶部 `DATA` 段或 `--data my.json`
- ⚠️ HTML 交付统一用 `python3 scripts/deliver.py <文件或目录> --title X`——**默认只本地交付 HTML，不上传任何平台**（退出码 0）；确认内容无敏感信息后，再加 `--publish` 显式上传飞书（见下方「模块边界」）。`--publish` 缺凭据 / 缺 `FEISHU_BOX_COMPONENT_ID` / 无发布器时会说明原因并**退出码 2**，不要把它当成"已发出"；先用 `--check` 探测
- ⚠️ HTML 发送前若环境有截图工具（如 Playwright）**截图自查对比度**；无则跳过。iframe 嵌入环境（很多富文本/文档组件）无 same-origin，页内锚点必须用 JS `scrollIntoView`（详见 html-delivery.md §7）

## 工作流程

| Step  | 任务                                                         | 命令 / 参考                                                  |
| ----- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| 1     | 查偏好初始化状态                                             | `python3 scripts/travel_db.py is_initialized`                |
| 2     | 渐进式补齐偏好（不做问卷，一轮 ≤3 问）                       | `references/preference-fields.md`                            |
| 3     | 核对行程输入合同（抵离时刻 / 出发地 / 人数 / 币种 / 硬约束） | `references/trip-info-fields.md`                             |
| 4     | 搜索目的地最新信息（10 主题）                                | `references/destination-research.md`                         |
| 5     | 生成完整产出（日程 / 预算 / 清单 / 禁忌 / 准备 timeline）    | `references/plan-generation.md`                              |
| 6     | 产出自查（交通 / 开放时间 / 预算加总 / 节奏 / 硬约束零违规） | `references/plan-generation.md` §产出自查                    |
| 7     | 用户确认后：存行程 + 锁定已确认项；再问是否沉淀偏好          | `python3 scripts/travel_db.py add_trip --file trip.json` → `lock <trip_id> "<内容>"`（规则 10） |
| **8** | **（可选）把 Step 5 内容做成 HTML 单页并交付**               | `references/html-delivery.md` → `python3 scripts/deliver.py` |

> **Step 8 何时做**：用户想要"好看的攻略 / 发给同行 / 精美文档 / 单页"时。**默认先给 markdown（Step 5）**，HTML 是升级交付，非每次必做。做时严守规则 8。

## 快速模式（不跑全管线）

不是每个请求都值得走完 8 步。以下三类**按需最小化执行**，几分钟内回答，不出整份攻略：

- **空档填充**——"我在 X 附近有 2 小时"：给 2-3 个 15 分钟半径内的选项（一个景点 / 一顿吃的 / 一个能坐下的），各带步行时间、地图链接、折返 deadline，以及**唯一值得搜一次的事：确认它现在开着**。≤3 次搜索。
- **单日行程**——"在罗马就一天怎么安排"：只跑 Step 4 的节假日冲突检查 + Step 5 的当日日程 + Step 6 自查；路线骨架、机票酒店全部跳过。这是「不是整趟旅行」里最常见的请求。
- **临场重排**——"错过火车了 / 下暴雨"：按规则 10 只重建受影响的那一天，锁定项不动，只重新核实变动的交通衔接；不要整包重新生成。生成日程时预打的弹性标记（见 `plan-generation.md` §弹性标记）在这里兑现。

## 配套资源

- `scripts/travel_db.py` —— 数据库：偏好/行程/锁定（数据目录见下）
- `scripts/plan_generator.py` —— 确定性计算：预算分解/装备清单/准备 timeline（**缺输入报错**；不生成行程内容，行程由你按 plan-generation.md 写）
- `scripts/README.md` —— **HTML 交付管线**（deliver/map/发布/配图脚本）用法、依赖、风险
- `references/preference-fields.md` —— 渐进式偏好收集 + 存储 schema + 保存代码
- `references/trip-info-fields.md` —— **行程输入合同**（必备字段/硬软约束/锁定） + `add_trip` 示例
- `references/destination-research.md` —— 10 个搜索主题 + 关键问题
- `references/plan-generation.md` —— 产出 5 部分样例 + 代码
- `references/travel_guidelines.md` —— 综合指南：研究/预算/行程/装备/安全
- `references/cultural_etiquette.md` —— 文化禁忌模板（国家特定）
- `references/html-delivery.md` —— **Step 8 骨架方法论**（一屏一天/约束时间轴/地点色系统/配色推导/地图/iframe交互/发布）
- `references/examples/` —— 黄金范例（印尼潜水攻略单页 + 代表块，数据已脱敏/去具体日期）。**只读学骨架，不照抄皮肤**

> **降级**：若某 reference/script 文件缺失，跳过该增强步骤、用你自身能力完成对应部分，**不要中止整个任务**。

## 数据布局

```
$TRAVEL_PLANNER_HOME/            # 环境变量指定；缺省 = ~/.travel_planner/
├── preferences.json             # 单一偏好（渐进式收集 + 慢慢演进）
└── trips.json                   # 多个行程（idea / upcoming / current / past 四态）
```

宿主可设 `TRAVEL_PLANNER_HOME` 把数据放到该 agent 的工作区内，实现多用户/多 agent 隔离（脚本只会给**自己新建**的目录/文件设 0700/0600，不会改已存在目录的权限）。写入是原子的；若某个 JSON 损坏，脚本会把它改名为 `*.corrupt-<时间>` 保留并报错，**不会静默当成空库覆盖**——看到这个报错先把损坏文件给用户看。

## Evals

**可运行测试**（`python3 tests/test_travel_db.py` + `python3 tests/test_plan_generator.py` + `python3 tests/test_security.py`，纯标准库）：

- `test_travel_db.py`（31 例）— 行为 + 隐私 + 数据完整性：偏好读写、行程 CRUD、锁定/解锁、`update_trip` 不可覆盖 locked、CLI 命令（含 `save_preferences` / `add_trip` / `reset --yes`）、原子写（失败写不动原文件）、损坏 JSON 改名保留并报错、并发写不丢更新、只给自建目录设 0700/0600、已存在目录权限不动、数据目录隔离、已删功能（含 stats/export）不复现
- `test_plan_generator.py`（23 例）— 输入校验与确定性：缺预算/天数/币种/气候/日期必须 `ValueError`；分类合计 + 应急预留 == 总预算精确到分（含 1234.56 之类的刁钻数）；自定义 `allocations` 校验；带时区日期可用；装备清单顺序稳定、按天数算件数；占位行程生成器已删不复现
- `test_security.py`（17 例）— 安全边界与交付语义：飞书 URL 白名单（7 种伪装全拒）、默认本地交付不读凭据、`--check` 退出码 0 且报告组件 id、`--publish` 缺凭据/缺组件 id 退出码 2、发布器失败退出码 3、白名单环境变量透传、订票链接对随仓范例注入成功且幂等、XSS 转义、发布器不从 CWD 加载
- 三者应全绿；改动脚本后先跑通再发布。

**触发正例**（should_load）：

- "下个月去 Barcelona 7 天，预算 2500 美金" → load 主流程
- "推荐一个适合我的目的地" → load + 调偏好匹配
- "我去东京玩，按我喜好规划下" → load
- "出发前需要做什么准备？" → load + 准备 timeline
- "把这份攻略做成好看的单页发我" → load + Step 8 HTML 交付

**负例**（should NOT load）：

- "Tokyo 的签证怎么办" → 签证是确定性查询，用搜索
- "帮我订机票" → 实际预订需专门工具
- "某餐厅怎么样" → 单店评价，普通搜索即可
- "我现在登机口在哪" → 实时航班查询，不在 scope

**已知失败**（沉淀为规则/gotcha）：

- ❌ 已存偏好还再问 → 规则 1
- ❌ 通用攻略没贴偏好 → 规则 2
- ❌ 每天 8 景点暴走 → 规则 3
- ❌ 没标 Book NOW 致售罄 → 规则 5
- ❌ HTML 照抄范例配色跨目的地套用 → 规则 8
- ❌ 凭记忆写官网/预订链接（"应该是这个域名吧"）→ 规则 7b：核实不了就只给搜索入口，**编一条 URL 比不给更糟**
- ❌ 缺信息静默按"7 天 / 预算 0"生成假产出 → 规则 9（脚本已改为报错）
- ❌ 局部修改重写了用户已确认的预订 → 规则 10（locked 数据层兜底）
