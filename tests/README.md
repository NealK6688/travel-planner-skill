# tests

可运行 eval，纯 Python 标准库，零第三方依赖，全程离线（不联网、不读真实凭据、每例独立临时目录）。改动脚本后先跑通再发布。

```bash
python3 tests/test_travel_db.py        # 行为 + 隐私 + 数据完整性 + 锁定
python3 tests/test_plan_generator.py   # 输入校验 + 精确加总 + 确定性
python3 tests/test_security.py         # 安全边界 + 交付语义 + 订票链接
```

## test_travel_db.py（31 例）

- 偏好读写往返、行程 CRUD、CLI 命令（`is_initialized` 等，以及 `save_preferences` / `add_trip` 从 stdin 或 `--file` 读 JSON、`reset --yes`）
- **锁定（修改闭环，规则 10）**：`lock/unlock/locked` 往返；`update_trip` 在数据层拒绝覆盖 `locked`
- **数据完整性**：写入原子（序列化失败原文件逐字节不变）；损坏 JSON 被改名为 `*.corrupt-<时间>` 保留并抛 `TravelDbCorruptError`（CLI 退出码 3，无 traceback）；文件锁可重入、并发 `add_trip` 不丢更新；UTF-8 不转义
- **隐私**：自建数据目录 `0700` / JSON `0600`（仅本人可读）；**已存在的目录权限不动**；`TRAVEL_PLANNER_HOME` 隔离
- **回归防护**：已移除功能不得复现——记账/归档（`add_expense` / `move_trip_to_past` 等）与 `stats` / `export`

## test_plan_generator.py（23 例）

- 缺预算 / 天数 / 币种 / 气候 / 出发日期 → 必须 `ValueError`，禁止静默默认（曾经的"7 天、预算 0"）；bool 与小于 1 分的预算被拒
- 预算分解：分类合计 + 应急预留 **== 总预算精确到分**（1234.56 / 999.99 等刁钻数），四舍五入余数归最大占比类；`allocations` 自定义占比校验（键齐全、非负、合计 1）
- 准备时间线：带时区 / 带时刻的 ISO 串可用；按距出发天数分桶（≥90 / ≥60 / ≥30 / ≥14 / ≥7 / 出发前一天）
- 装备清单：顺序在不同进程、不同哈希种子下稳定；上衣件数按 `ceil(天数/7)*5` 计算
- **死代码回归**：占位行程生成器（`generate_daily_itinerary` / `generate_trip_plan`）已删不得复现；全脚本无 "to be customized" 残留

## test_security.py（17 例）

- **飞书 URL 白名单**：7 种伪装（http 降级 / 路径 / fragment / userinfo / 子域 / 端口 / query）必须全拒，合法官方域放行（有正向断言）
- **交付语义**：`deliver.py` 默认本地交付、不读凭据、退出码 0；`--check` 恒退出码 0 并报告 `FEISHU_BOX_COMPONENT_ID` 是否已设；`--publish` 缺凭据或缺组件 id → 退出码 2；`--doc` 用在不支持的路线 → 退出码 2；发布器失败 → 退出码 3；只把白名单环境变量透传给发布器，密钥不出现在输出里
- **订票链接**：对随仓范例 `references/examples/indonesia-v2.html`（格式化 HTML）注入成功；压缩页面同样可用；样式只插一次且重复执行幂等；缺 `</style>` 时自行补 `<style>`；找不到住宿卡 → 退出码 1 且不写文件；酒店字段 HTML 转义、`official` 只放行 http/https
- **发布器防劫持**：绝不从当前工作目录加载发布器（防同名恶意脚本窃密钥）；`--help` 不需要凭据

不使用真实凭据、不实际上传、不访问网络。
