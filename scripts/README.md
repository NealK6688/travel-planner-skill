# scripts/ — 旅游攻略生产管线

两组脚本：**内容/数据**（原有）和 **HTML 交付**（从印尼黄金范例固化）。
详细方法论见 `../references/html-delivery.md`。

## 内容/数据（原有）

| 脚本                | 作用                                                                                                         |
| ------------------- | ------------------------------------------------------------------------------------------------------------ |
| `travel_db.py`      | 偏好/行程/锁定持久化（`$TRAVEL_PLANNER_HOME`，缺省 `~/.travel_planner/`）。CLI：`is_initialized` / `get_preferences` / `get_trips [status]` / `save_preferences [--file F]`（JSON 从文件或 stdin）/ `add_trip [--file F] [--status S]`（打印 trip_id）/ `lock <id> "<内容>"` / `unlock <id> <n>` / `locked <id>` / `reset --yes`。原子写；损坏文件改名 `*.corrupt-<时间>` 保留并报错（退出码 3）；文件锁防并发丢更新。退出码 0 成功 / 1 命令失败 / 2 用法或输入错 / 3 数据损坏 |
| `plan_generator.py` | 确定性计算：预算分解（分类 + 应急预留 == 总预算精确到分，`allocations` 自定义占比）/ 装备清单（5 类、顺序稳定）/ 准备 timeline（按距出发天数分桶）。**缺输入 ValueError**（特性）；不生成行程内容 |

## HTML 交付管线（第 8 步用）

按需取用，**不是每趟都要跑全套**。典型顺序：

```
[撰写] 模型直接写单页 HTML（非脚本，方法论见 html-delivery.md）
  ↓
[地图] fetch_coastline.py --bbox <s,w,n,e>  →  make_map.py  →  SVG
  ↓
[增补·可选] add_booking_links.py（住宿卡附官网/携程/Booking/Airbnb 链接）
  ↓
[配图·可选] find_spot_photos.py → contact_sheet.py → 人工选 →（模型直接写 <figure>）
  ↓
[拆块·可选] split_blocks.py（想逐块嵌飞书、每块单独评论时才用）
  ↓
[发布] deliver.py（统一入口：探测凭据→直发飞书/降级退回HTML）
```

**交付统一走 `deliver.py`**，别手工拼发布命令（命令在 skill 根目录执行）：

```bash
python3 scripts/deliver.py <攻略.html> --title "X攻略"              # 默认：只本地交付 HTML，不上传（退出码 0）
python3 scripts/deliver.py <攻略.html> --title "X攻略" --check      # 只探测：凭据来源 / 发布器 / FEISHU_BOX_COMPONENT_ID
python3 scripts/deliver.py <攻略.html> --title "X攻略" --publish    # 显式上传飞书（单页）
python3 scripts/deliver.py <blocks目录/> --title "X攻略" --publish   # 显式上传飞书（多块，有序）
```

`--publish` 才读凭据（`FEISHU_APP_ID/SECRET` 环境变量、`~/.feishu-cli/config.yaml`、`~/.lark-cli/config.json` 任一），并要求 `FEISHU_BOX_COMPONENT_ID`。单页优先用宿主提供的单页发布器（`PUBLISH_FEISHU_BOX` / `TRAVEL_PUBLISHER_DIRS`），没有就把单页当 1 块走 `build_feishu_doc.py`。**退出码**：0 = 本地交付或发布成功（发布成功时 stdout 最后一行是文档链接）；1 = 目标不存在或目录里没有 `*.html`；2 = 要求发布但缺凭据/缺组件 id/无发布器，或 `--doc` 用在不支持它的路线上（已打印原因，**不算已发出**）；3 = 发布器执行失败或没返回链接。

| 脚本                   | 档位            | 说明                                                                           |
| ---------------------- | --------------- | ------------------------------------------------------------------------------ |
| `make_map.py`          | 引擎通用/数据换 | 纯标准库自绘 SVG 地图（投影/裁剪/比例尺/指北针）。`--geo-dir` / `--out` / `--no-coast` / `--data FILE`；换目的地的省事做法：`--dump-data my.json` 导出印尼示例数据层 → 改坐标/面板/航段/配色 → `--data my.json` 回灌。**先跑 fetch_coastline** |
| `fetch_coastline.py`   | 通用            | make_map 的地理数据前置（Overpass 岸线 + Natural Earth）。`--bbox s,w,n,e` 必填；内陆 `--skip-osm`；已有 NE 数据 `--skip-ne`；目录 `--out` / `TRAVEL_PLANNER_GEO_DIR` |
| `add_booking_links.py` | URL 构造器通用  | `--src <攻略.html> --data hotels.json`；`ctrip()/booking()/airbnb()` 构造搜索页链接（不编深链）；住宿卡匹配容忍格式化 HTML；找不到卡片报错退出 |
| `build_feishu_doc.py`  | 有序多块发布器  | `--dir <blocks目录> --title X`；需 `FEISHU_BOX_COMPONENT_ID`。⚠️ 单页发布器 index 固定会让多块**倒序**；多块必用本脚本 |
| `split_blocks.py`      | 参考            | `--src <单页.html> --out <目录>` 拆单页为独立块；section-id 映射是模板，按新页面改 |
| `find_spot_photos.py`  | 可选            | `--spots spots.json`（`[{"name","lat","lon"}]`）`--out photo_cands.json` 从 Wikimedia Commons 找候选图；全部失败退出码 2 |
| `contact_sheet.py`     | 可选            | `--cands photo_cands.json --out sheet.png [--page N] [--only 名字…]` 拼联系表供人工选 |

## 依赖

- **Python3 标准库**：map / coastline / booking / feishu / split 全部零 pip。
- **Pillow (PIL)**：**仅** `contact_sheet.py` 需要 → `pip3 install Pillow`（缺失时脚本友好退出，不 traceback）。
- **飞书发布配置**：`FEISHU_APP_ID/SECRET`（或 `~/.feishu-cli/config.yaml` / `~/.lark-cli/config.json`）+ **`FEISHU_BOX_COMPONENT_ID`**（HTML 组件 id，租户特定，由租户管理员提供）。
- **网络取数 UA**：`TRAVEL_PLANNER_UA` 可覆盖（Overpass / Wikimedia 要求可识别的 User-Agent）。
- **Playwright**：这些脚本**都不用**；仅"HTML/SVG 截 PNG 自查"时才需要（不在本管线内）。

## 已知风险（跑之前知道）

1. **make_map 先取数**：地理数据缺失时会报错并打印该跑的 `fetch_coastline` 命令；内陆目的地 `fetch_coastline --skip-osm` + `make_map --no-coast`。数据层不换就是印尼地图。
2. **Wikimedia 图片**：冷门景点覆盖参差；许可混杂（CC BY / CC BY-SA），**走公开托管时署名+许可链接是硬义务**（本地/内部文档无碍）。走公网前另做敏感自查（真名/他人照片/内部信息，见 `html-delivery.md` §交付）。
3. **飞书发布需租户配置**：`build_feishu_doc.py` 全部读环境变量，无硬编码。发飞书前须设 `FEISHU_APP_ID`/`FEISHU_APP_SECRET`（或 `~/.feishu-cli/config.yaml`）+ `FEISHU_BOX_COMPONENT_ID`（HTML 组件 id，租户特定，本 skill 不猜它怎么获取，请向租户管理员要）；可选 `FEISHU_OWNER_OPENID`（授权对象）、`FEISHU_BASE_URL`/`FEISHU_DOC_URL_PREFIX`（换 larksuite/自建时改）。`deliver.py --check` 会把缺哪项列出来。
4. **Overpass 限流**：`fetch_coastline` 有 3 次重试+退避，仍可能超时；失败即报错不出空图。

## 反模板铁律

范例在 `../references/examples/`（印尼 v2 单页 + spec + 4 个代表块）。**只读它学骨架，不照抄配色/母题**——每个目的地按 `html-delivery.md` §5 重新推导配色、§4 重分地点色、§3 换约束时间轴。照抄印尼皮肤 = 千篇一律套模板，本 skill 明令禁止（见 html-delivery.md 第一铁律）。
