# tests

可运行 eval，纯 Python 标准库，零第三方依赖。改动脚本后先跑通再发布。

```bash
python3 tests/test_travel_db.py        # 行为 + 隐私 + 锁定
python3 tests/test_plan_generator.py   # 输入校验 + 死代码回归
python3 tests/test_security.py         # 安全边界
```

## test_travel_db.py（行为 + 隐私 + 锁定）

- 偏好读写往返、行程 CRUD、CLI 命令（`is_initialized` 等）
- **锁定（修改闭环，规则 10）**：`lock/unlock/locked` 往返；`update_trip` 在数据层拒绝覆盖 `locked`
- **隐私**：数据目录 `0700` / JSON `0600`（仅本人可读）、`TRAVEL_PLANNER_HOME` 隔离
- **回归防护**：已移除功能不得复现——记账/归档（`add_expense` / `move_trip_to_past` 等）与 `stats` / `export`

每个用例用独立临时 `TRAVEL_PLANNER_HOME`，不碰真实用户数据。

## test_plan_generator.py（输入校验，规则 9）

- 缺预算 / 天数 / 币种 / 气候 / 出发日期 → 必须 `ValueError`，禁止静默默认（曾经的"7 天、预算 0"）
- 预算分解：分类加总 = 总预算，且带 10-20% 应急预留（规则 4）
- **死代码回归**：占位行程生成器（`generate_daily_itinerary` / `generate_trip_plan`）已删不得复现；全脚本无 "to be customized" 残留

## test_security.py（安全边界）

- **飞书 URL 白名单**：7 种伪装（http 降级 / 路径 / fragment / userinfo / 子域 / 端口 / query）必须全拒，合法官方域放行
- **凭据边界**：`deliver.py` 默认本地交付、不读凭据；`--publish` 才上传
- **XSS**：订票链接注入对酒店字段 HTML 转义、`official` URL 只放行 http/https
- **发布器防劫持**：绝不从当前工作目录加载发布器（防同名恶意脚本窃密钥）

不使用真实凭据、不实际上传。
