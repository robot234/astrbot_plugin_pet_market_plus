# 宠物市场插件 - 功能路线图

## v2.5.0 已完成：轻松挂机娱乐化

- 新增每日挂机结算和 72 小时离线补领。
- 日常任务、宠物委托和职业晋升移除强制刷取压力。
- 债务、医疗、公司、赌场、犯罪和监狱统一加入轻量保护规则。
- 新增旧存档债务/刑期迁移及 30 天每日挂机模拟测试。

> 状态更新（v2.4.0）：本文较早期的“待实现”条目中，职业晋升任务、隐藏职业、豪宅、世界新闻、奇遇、K 线/持仓图和异步通知均已存在实际代码或入口。后续维护应以 `FUNCTION_OVERVIEW.md` 和 `/宠物菜单` 为现状基线，本文件保留作历史设计参考。

## v2.4.0 已完成的工程优化

- 全部注册指令都可从菜单发现，停用玩法进入独立兼容区。
- WebUI 配置 schema 与核心代码直接读取项建立自动一致性测试。
- 后台任务统一跟踪，插件卸载时完整取消和等待。
- 存档增加版本化外层、保存时间和备份轮换。
- 打工、训练、PK 的跨系统叠加效果增加可配置上限。
- 抽取无 AstrBot 依赖的 `gameplay_rules.py`，便于数值模拟和单元测试。

## ✅ 已完成：职业技能加成展示

- **职业面板**：`/职业` 与 `/职业技能` 中展示「📊 当前技能加成：打工+15% | 刑期-10% | ...」
- **行动反馈**：打工、坐牢、抢劫、走私、越狱、监狱劳动、卖出、转账、21点/轮盘/老虎机、宠物逃跑、搜查、赌石、购买宠物 等操作成功时，在反馈中追加「（技能：xxx）」提示

---

## 历史设计提案（多项现已实现）

### 1. 职业进阶任务

**概念**：升级不再仅靠经验，需完成特定「晋升任务」。

**实现思路**：
- 新增 `CAREER_PROMOTION_TASKS`：`{career_id: {level: {task_type, target_count, desc}}}`
- 示例：警察 Lv.10 需 `search_success_count >= 50`
- 用户数据新增 `career_task_progress`: `{task_type: count}`
- 在 `_gain_career_exp` 升级前检查任务是否完成；未完成则卡级并提示任务进度

**数据字段**：
```python
user["career_task_progress"] = {"search_success": 12, "rob_success": 3, ...}
```

---

### 2. 隐藏职业/成就

**概念**：基于行为解锁隐藏职业或成就称号。

**实现思路**：
- 新增 `HIDDEN_CAREERS`：`{"phoenix": {"name": "不死鸟", "unlock": "suicide_fail_7_days"}, "beggar_king": {"name": "丐帮帮主", "unlock": "value_zero_10_times"}}`
- 用户数据新增 `hidden_careers_unlocked`: `[]`，`achievement_stats`: `{suicide_fail_streak: 0, value_zero_count: 0}`
- 在跳楼、身价变动等逻辑中更新统计，满足条件时解锁
- 隐藏职业可加入 `CAREER_DEFINITIONS` 或单独列表，转职时需满足解锁条件

---

### 3. 宠物住所/房地产

**概念**：为宠物购买豪宅，提供体力回复或身价 Buff，房产可抵押/变现。

**实现思路**：
- 新增 `PET_MANSIONS`：`{1: {name, price, work_buff, train_buff, stamina_regen}, ...}`
- 用户数据已有 `houses`（公寓），可扩展为 `houses: [{type, level, pet_ids}]` 或新增 `mansion_id`
- 打工/训练时根据住所类型应用 Buff
- 抵押：将房产价值折现为贷款额度或一次性金币

---

### 4. 城市突发新闻

**概念**：定时随机世界新闻，影响全局收益（如虚拟币暴跌、警察大扫除）。

**实现思路**：
- 新增 `WORLD_NEWS`：`[{id, prob, duration_hours, effects: {market_crypto_mult: 0.7}, message}]`
- 群组数据新增 `world_news`: `{active_id, until_ts}`
- 定时任务（如每小时）随机判定是否触发新闻；市场更新、搜查成功率等读取 `world_news` 应用效果
- 新闻发布：群发一条「📰 突发：xxx」消息（需 bot 有群发权限）

---

### 5. 奇遇系统

**概念**：打工/训练时低概率触发 NPC 对话，赠送金币可能获得道具。

**实现思路**：
- 新增 `ENCOUNTERS`：`[{id, prob, trigger: "work", npc, choices: [{cost, reward_item, prob}]}]`
- 打工/训练成功时 `random.random() < 0.02` 触发奇遇
- 进入分支：发送 NPC 对话，等待用户选择（如「赠送 100 金币」），根据选择结算奖励

---

### 6. 可视化图表

**概念**：K 线图、持仓饼图等图片生成。

**实现思路**：
- 使用 `matplotlib` 或 `echarts` 生成图片
- K 线：读取 `market_data` 中标的的 `price_history`，绘制 candlestick
- 持仓饼图：根据 `holdings` 各标的市值占比绘制 pie chart
- 通过 `html_render` 或直接生成 PNG 返回

---

### 7. 异步通知系统

**概念**：股价大幅波动或宠物被购买时私聊提醒。

**实现思路**：
- 依赖 AstrBot 的私聊 API：`event.bot.send_private_message(user_id, msg)`
- 市场更新时：遍历持仓用户，若某标的涨跌超阈值，加入通知队列
- 宠物被购买时：在 `purchase_pet` 中，购买成功后对原主人发送私聊
- 需考虑频率限制，避免刷屏

---

## 实现优先级建议

| 优先级 | 功能           | 复杂度 | 依赖           |
|--------|----------------|--------|----------------|
| P0     | 职业进阶任务   | 中     | 无             |
| P0     | 隐藏职业/成就  | 中     | 无             |
| P1     | 宠物豪宅       | 中     | 公寓系统已有   |
| P1     | 城市突发新闻   | 中高   | 定时任务、群发 |
| P2     | 奇遇系统       | 高     | 分支对话、状态机 |
| P2     | 可视化图表     | 中     | matplotlib 等  |
| P3     | 异步通知       | 中     | Bot 私聊 API   |
