# 偏好库 · 渐进式收集

**不做首次问卷。** 偏好是交付价值的副产品，不是使用门槛：

1. **首次使用**：从用户消息 + 宿主记忆（SKILL.md 规则 0）预填；仍缺的字段里，只挑**真正改变本次方案**的问，**最多 3 个**（通常是：预算档 / 节奏 / 忌口 三者中缺的那几个）。其余用行业常规值并在产出中显式标注"按 X 假设，可改"
2. **先交付，后沉淀**：行程交付且用户认可后，再问一句"要不要记住 X？"。**只保存用户明确说过或纠正过、且下次旅行仍适用**的偏好——忌口、作息、住宿类型是；"这次想去海边"不是
3. **本次要求永远覆盖长期偏好**：旧偏好只用于预填空缺，绝不拿旧记录跟用户当前说法争辩

## 存储 schema（6 类）——这是"可以记什么"，不是问卷

### 1. Travel Style & Budget

- Budget level: `budget` / `mid-range` / `luxury`
- Travel pace: `relaxed` / `moderate` / `packed`
- Accommodation preferences: `hostel` / `hotel` / `Airbnb` / `resort` / `boutique`
- Travel companions: `solo` / `couple` / `family` / `group`

### 2. Interests & Activities（多选）

- Sightseeing & landmarks
- Food & culinary experiences
- Adventure & outdoor activities
- Culture & history
- Beach & relaxation
- Nightlife & entertainment
- Shopping
- Nature & wildlife
- Photography
- Wellness & spa

### 3. Dietary（口味偏好）

- Dietary preferences: `vegetarian` / `vegan` / `gluten-free` / 忌口口味
- Fitness level（体力，用于控制日程强度）

> **⚠️ 敏感类别不主动收集**（与 SKILL.md 规则 0 一致）：**医疗性过敏、健康状况、无障碍需求**属于敏感个人信息——**不要主动问、不要从记忆里扒、不要落盘到 `preferences.json`**。仅当用户**本次对话主动说明**时，纳入本次规划考量；除非用户明确要求"记住"，否则不写入长期偏好库。

### 4. Languages & Skills

- Languages spoken
- Travel experience level
- Comfort with adventure

### 5. Previous Travel

- Countries / cities visited
- Favorite destinations
- Bucket list destinations + 注释

### 6. 作息 / 节奏（重要！）

- 早起 / 夜猫子
- 不接受的时段（如不接受早 8 点出发）

## 保存示例（用户认可后才存，见上方第 2 条）

命令行（在 skill 根目录；JSON 对象写进文件或从 stdin 传入）：

```bash
python3 scripts/travel_db.py save_preferences --file prefs.json
```

Python（等价；片段假定在 skill 根目录运行）：

```python
import sys; sys.path.insert(0, 'scripts')
from travel_db import save_preferences

# 只存用户明确说过/纠正过的字段——不要为了填满 schema 而编造
preferences = {
    "budget_level": "mid-range",
    "dietary_restrictions": ["vegetarian"],
    "pace_preference": "moderate",
    "circadian": "夜猫子，行程不要排太早"
}

save_preferences(preferences)
```
