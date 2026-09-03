# travel-planner

一个 **Claude Agent Skill**：会记住用户偏好、生成完整行程，并能把攻略做成移动端优先的精致 HTML 单页。面向任意 agent / LLM（含非 SOTA 模型），自包含、可移植。

> 通用 LLM 给的是"标准攻略"。这个 skill 给的是**记得你偏好、且能做成杂志级单页**的攻略。

| 封面 · 路线速览 | 约束时间轴 · 逐日行程 | 比价 · 每条链接生成时验过 |
| :---: | :---: | :---: |
| ![cover](docs/showcase/cover.webp) | ![timeline](docs/showcase/timeline.webp) | ![booking](docs/showcase/booking.webp) |

*真实产出（印尼潜水 + 火山 14 天，示例已随仓库附带：`references/examples/indonesia-v2.html`）。每个目的地一套皮肤——换目的地时骨架复用、视觉重做，不套模板。*

## 它解决什么

问 AI 规划旅行的三个通病：

- **不记得你** — 每次重问忌口/预算/作息
- **千篇一律** — 给所有人同一份通用行程
- **产物难看** — 一坨 markdown，发同行看体验差

## 核心能力

1. **跨会话偏好记忆** — 饮食/住宿/作息/节奏/兴趣存本地库，渐进式收集（一轮 ≤3 问），第二次只问这次缺的
2. **约束驱动 + 可修改** — 硬约束（已订航班/酒店、不可动日期）零违规；已确认项可 `lock` 锁定，改行程只重排未锁部分；缺关键输入（天数/预算/币种）时**报错追问而非默默编数**
3. **完整产出** — 逐日行程 + 预算(带 10-20% 应急预留) + 装备清单 + 文化禁忌 + 出发前倒排 timeline（热门项标 "Book NOW"）
   - **反幻觉三条硬规则**：车程/船程时间必须搜索核实、禁凭空估算（规则 7）；写进攻略的链接必须当场核实，核实不了只给搜索入口、**绝不编 URL**（规则 7b）；预算由代码硬加总，`分类合计 + 应急预留 == 总预算` 精确到分，缺预算/天数/币种直接报错（规则 4/9，见 `scripts/plan_generator.py`）
4. **可选的精致 HTML 单页** — 一屏一天信息架构、把领域硬约束画成"约束时间轴"（潜水禁飞/高原海拔/时差/签证时限）、每地点专属色系统、按目的地主题推导配色、等比例真地图；可选发布到飞书文档（需租户配置，且必须显式 `--publish`）

## 快速开始

```bash
# 1. 无需安装依赖（核心为 Python3 标准库；可选照片管线需 Pillow）
# 2. 让 agent 加载本 skill，然后直接说需求：
#    "下个月去冰岛 8 天，预算两万，帮我规划"
#    "把这份攻略做成好看的单页发我"

# 数据库自检（首次）：
python3 scripts/travel_db.py is_initialized
```

## 目录结构

```
SKILL.md                     # agent 入口：触发条件 / 8 步工作流 / 规则 / gotchas
references/
  ├── html-delivery.md       # ★ HTML 单页骨架方法论（一屏一天/约束时间轴/配色推导/地图/发布）
  ├── examples/              # 黄金范例（印尼潜水攻略单页 + 代表块，已脱敏）——只读学骨架，勿照抄皮肤
  ├── preference-fields.md   # 偏好字段
  ├── trip-info-fields.md    # 行程字段
  ├── destination-research.md# 目的地调研 10 主题
  ├── plan-generation.md     # 产出格式
  ├── cultural_etiquette.md  # 文化禁忌模板
  └── travel_guidelines.md   # 综合指南
scripts/
  ├── travel_db.py           # 偏好/行程/锁定持久化
  ├── plan_generator.py      # 预算/装备/timeline 计算（缺输入报错，不生成行程）
  ├── deliver.py             # ★ 统一交付入口（默认本地交付；--publish 才上传，缺配置退出码 2 并说明）
  ├── make_map.py            # 等比例地图 SVG 引擎（纯标准库；顶部 DATA 段 / --data 按目的地换数据）
  ├── fetch_coastline.py     # 地图地理数据前置（内陆加 --skip-osm）
  ├── build_feishu_doc.py    # 有序多块文档发布器
  ├── add_booking_links.py   # 住宿卡订票链接
  ├── split_blocks.py        # 拆单页为独立块
  ├── find_spot_photos.py    # 可选：Wikimedia 景点配图
  ├── contact_sheet.py       # 可选：候选图联系表
  └── README.md              # 脚本管线用法/依赖/风险
```

## 设计原则

- **副作用隔离** — 核心层（规划 + 生成本地 HTML）零外部副作用，无需任何凭据。发布到飞书等外部平台是**独立可选层**，必须显式 `deliver.py --publish` 才触发，默认只本地交付。"发出去"永远是用户明确的动作，不会悄悄发生。
- **完全通用化** — 不绑定任何平台/个人配置。数据路径、偏好来源、交付平台皆可配置，缺失时自动降级不崩溃。
- **弱模型友好** — 命令均可直接复制执行；每个外部依赖点都有显式降级，"不因缺某项而罢工"。
- **反模板铁律** — HTML 视觉必须按目的地定制。范例只供学习**骨架**（信息架构/时间轴手法/配色推导方法），**严禁照抄皮肤**（配色/母题）——照搬不同目的地=千篇一律套模板，本 skill 明令禁止。

## 配置（环境变量，全部可选）

| 变量                                           | 作用                                | 缺省                           |
| ---------------------------------------------- | ----------------------------------- | ------------------------------ |
| `TRAVEL_PLANNER_HOME`                          | 偏好/行程数据目录                   | `~/.travel_planner/`           |
| `FEISHU_APP_ID` / `FEISHU_APP_SECRET`          | 飞书发布凭据（仅 `--publish` / `--check` 时读取） | 读 `~/.feishu-cli/config.yaml` 或 `~/.lark-cli/config.json` |
| `FEISHU_BOX_COMPONENT_ID`                      | 飞书 HTML 组件（妙笔BOX）的组件 id，**租户特定**，需由租户管理员提供；走 `build_feishu_doc.py` 路线（多块，或没有单页发布器时的单页）必填，`deliver.py --check` 会检查 | —（缺失时 `--publish` 退出码 2） |
| `FEISHU_OWNER_OPENID`                          | 文档授权对象                        | 不额外授权                     |
| `FEISHU_BASE_URL` / `FEISHU_DOC_URL_PREFIX`    | 换 larksuite/自建时改               | 飞书国内                       |
| `PUBLISH_FEISHU_BOX` / `TRAVEL_PUBLISHER_DIRS` | 可选的单页发布器位置；没有时单页自动走 `build_feishu_doc.py` | 无                    |
| `TRAVEL_PLANNER_GEO_DIR`                       | 地图地理数据目录                    | 系统临时目录                   |
| `TRAVEL_PLANNER_UA`                            | 取数脚本的 User-Agent               | `travel-planner-skill/1.0 (+repo)` |

**换交付平台**（Notion / 自建 CMS / 静态托管）：核心 HTML 生成与交付平台解耦，只需替换发布器。详见 `references/html-delivery.md`。

## 依赖

- **Python3 标准库** — 主流程零第三方包
- **Pillow** — 仅可选照片管线需要（`pip install Pillow`）
- **搜索工具** — 目的地实时信息（无则相关字段标"待核"）

## License

MIT — 见 [LICENSE](LICENSE)。示例攻略（`references/examples/`）与文档随仓库同一许可。
