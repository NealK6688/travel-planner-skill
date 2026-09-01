# scripts/ — 旅游攻略生产管线

两组脚本：**内容/数据**（原有）和 **HTML 交付**（从印尼黄金范例固化）。
详细方法论见 `../references/html-delivery.md`。

## 内容/数据（原有）

| 脚本                | 作用                                                                                                         |
| ------------------- | ------------------------------------------------------------------------------------------------------------ |
| `travel_db.py`      | 偏好/行程/锁定持久化（`$TRAVEL_PLANNER_HOME`，缺省 `~/.travel_planner/`）；`lock/unlock/locked` 支撑修改闭环 |
| `plan_generator.py` | 确定性计算：预算分解 / 装备清单 / 准备 timeline。**缺输入 ValueError**（特性）；不生成行程内容               |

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

**交付统一走 `deliver.py`**，别手工拼发布命令：

```bash
python3 deliver.py <攻略.html> --title "X攻略"    # 单页，自动探测→直发飞书或退回HTML
python3 deliver.py <blocks目录/> --title "X攻略"   # 多块有序
python3 deliver.py <攻略.html> --check            # 只探测能力不发布
```

它探测 feishu-cli / lark-cli / 环境变量任一凭据，有则直发妙笔BOX 返回 docx 链接，无则退回 HTML 文件路径（不崩溃）。

| 脚本                   | 档位            | 说明                                                                           |
| ---------------------- | --------------- | ------------------------------------------------------------------------------ |
| `make_map.py`          | 引擎通用/数据换 | 纯标准库自绘 SVG 地图（投影/裁剪/比例尺/指北针）。**先跑 fetch_coastline**     |
| `fetch_coastline.py`   | 通用            | make_map 的地理数据前置（Overpass 岸线 + Natural Earth）。内陆可 `--skip-ne`   |
| `add_booking_links.py` | URL 构造器通用  | `ctrip()/booking()/airbnb()` 直接可用；数据走 `hotels.json`                    |
| `build_feishu_doc.py`  | 有序多块发布器  | ⚠️ 官方 publish_feishu_box.py 硬编码 `index:0`，多块会**倒序**；多块必用本脚本 |
| `split_blocks.py`      | 参考            | 拆单页为独立块；section-id 映射需按新模板改                                    |
| `find_spot_photos.py`  | 可选            | 按坐标从 Wikimedia Commons 找景点候选图                                        |
| `contact_sheet.py`     | 可选            | 候选图拼联系表供人工选                                                         |

## 依赖

- **Python3 标准库**：map / coastline / booking / feishu / split 全部零 pip。
- **Pillow (PIL)**：**仅** `contact_sheet.py` 需要 → `pip3 install Pillow`。
- **feishu-cli 凭据**：`build_feishu_doc.py` 读 `~/.feishu-cli/config.yaml`（或 `FEISHU_APP_ID/SECRET` 环境变量）。
- **Playwright**：这些脚本**都不用**；仅"HTML/SVG 截 PNG 自查"时才需要（不在本管线内）。

## 已知风险（跑之前知道）

1. **make_map 开箱即错**：不先跑 `fetch_coastline` 则 `/tmp` 无数据→报错。内陆目的地跳过 coastline。
2. **Wikimedia 图片**：冷门景点覆盖参差；许可混杂（CC BY / CC BY-SA），**走公开托管时署名+许可链接是硬义务**（本地/内部文档无碍）。走公网前另做敏感自查（真名/他人照片/内部信息，见 `html-delivery.md` §交付）。
3. **飞书发布需租户配置**：`build_feishu_doc.py` 全部读环境变量，无硬编码。发飞书前须设 `FEISHU_APP_ID`/`FEISHU_APP_SECRET`（或 `~/.feishu-cli/config.yaml`）+ `FEISHU_BOX_COMPONENT_ID`（妙笔BOX 组件 id，租户特定）；可选 `FEISHU_OWNER_OPENID`（授权对象）、`FEISHU_BASE_URL`/`FEISHU_DOC_URL_PREFIX`（换 larksuite/自建时改）。
4. **Overpass 限流**：`fetch_coastline` 有 3 次重试+退避，仍可能超时；失败即报错不出空图。

## 反模板铁律

范例在 `../references/examples/`（印尼 v2 单页 + spec + 4 个代表块）。**只读它学骨架，不照抄配色/母题**——每个目的地按 `html-delivery.md` §5 重新推导配色、§4 重分地点色、§3 换约束时间轴。照抄印尼皮肤 = 千篇一律套模板，本 skill 明令禁止（见 html-delivery.md 第一铁律）。
