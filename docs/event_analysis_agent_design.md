# EventAnalysisAgent 技术方案

## Context

当前系统是被动响应式架构：用户发消息 → Router → SalesAgent/ServiceAgent 回复。PRD 要求的核心能力是"AI实时观察消费者行为→自主判断→主动触达"，这需要一个全新的**事件驱动型 Agent**。

EventAnalysisAgent 接收上游规范化的**事件流**（event stream），自主决策是否触发动作、触发什么动作、以及动作的具体内容。MVP 聚焦 Email + 站内消息两个通道，智能分级审批。

**核心设计原则：输入是事件流，不是单个事件。** 单个事件仅是事件流长度=1 的特例。Agent 理解的是行为序列，而非孤立事件。

---

## 1. 架构总览

```
前端埋点 → 后端规范化 → 标准事件流 API (ConsumerEventStream)
                              │
                              ▼
                    ┌──────────────────────────┐
                    │   EventAnalysisAgent     │
                    │                          │
                    │  1. 接收事件流             │
                    │  2. 分析行为模式           │
                    │  3. 查询用户上下文+历史动作 │
                    │  4. LLM 决策              │
                    │  5. 生成动作内容           │
                    │  6. 写入 ActionLog         │
                    └──────────┬───────────────┘
                               │
                    ┌──────────┴──────────┐
                    │                     │
              低风险(自动)           高风险(需审批)
                    │                     │
                    ▼                     ▼
             执行发送             写入 pending_approval
           (Email/站内消息)       等待商家 HITL 审批
                                     │
                               审批通过后执行发送

与现有 Agent 协同（共享数据层，非 Agent-as-Tool）：
  - EventAnalysisAgent 写入 action_log
  - SalesAgent 启动对话时读 action_log（普通 tool，零 LLM 成本）
  - EventAnalysisAgent 读 AgentContext 结构化摘要 + UserProfile（普通 tool）
```

---

## 2. 标准事件流 Schema

### 2.1 单个事件格式

上游（后端规范化层）推送的每个事件遵循统一格式：

```python
class ConsumerEvent(BaseModel):
    event_id: str              # 唯一事件 ID（幂等去重）
    event_type: str            # 事件类型，见下表
    shop_name: str             # 店铺标识
    customer_id: str | None    # 消费者 ID
    customer_email: str | None # 消费者邮箱
    session_id: str | None     # 关联的 Chatbot session（如有）
    timestamp: str             # ISO 8601
    payload: dict[str, Any]    # 事件具体数据
```

### 2.2 事件流格式

API 接收的是一个事件流，即按时间排序的事件列表：

```python
class ConsumerEventStream(BaseModel):
    """上游推送的事件流。单个事件是 length=1 的特例。"""
    shop_name: str
    customer_id: str | None
    customer_email: str | None
    events: list[ConsumerEvent]  # 按 timestamp 升序排列
    # 元信息：此事件流的触发原因（如"用户离开结算页"、"定时批量分析"等）
    stream_trigger: str | None = None
```

### 2.3 MVP 事件类型

| event_type | 触发时机 | payload 关键字段 |
|---|---|---|
| `page_view` | 用户访问页面 | url, referrer, duration |
| `product_view` | 用户查看商品详情 | product_id, variant_id, price |
| `add_to_cart` | 加入购物车 | product_id, variant_id, quantity, price |
| `checkout_started` | 进入结算 | cart_id, line_items, total |
| `checkout_abandoned` | 结算未完成离开 | cart_id, line_items, total, abandon_duration |
| `order_created` | 下单成功 | order_id, total, items |
| `search` | 站内搜索 | query, filters, result_count |
| `cart_abandoned` | 加购未结算 | cart_id, line_items |
| `session_start` | 用户进入店铺 | source, landing_page |
| `session_end` | 用户离开店铺 | duration, pages_viewed |

后续扩展：`wishlist_add`、`review_submitted` 等。

---

## 3. EventAnalysisAgent 设计

### 3.1 为什么是事件流而非单事件

Agent 分析的是**行为模式**，而非孤立事件：

| 事件流 | 解读 | 建议动作 |
|---|---|---|
| `product_view → product_view → product_view`（同商品反复看） | 犹豫期 | 站内消息推送折扣 |
| `add_to_cart → checkout_started → checkout_abandoned` | 高意图弃购 | Email 弃购挽回（含折扣） |
| `product_view → product_view`（不同商品，同类目） | 比价阶段 | 站内消息推荐最热销款 |
| `session_end`（浏览 5 分钟无加购） | 流失风险 | Email 新品/折扣引导回访 |
| `checkout_abandoned`（单独） | 可能只是比价 | 轻量站内消息提醒，不发邮件 |

### 3.2 Agent 定义

```python
# src/agents/event_analysis_agent.py

Agent[EventAnalysisContext](
    name="EventAnalysisAgent",
    model=config.GEMINI_AGENT_MODEL,
    instructions=event_analysis_instructions,  # 动态注入
    tools=[
        get_customer_interactions,  # 读取用户近期交互上下文
        get_user_profile,           # 读取用户画像
        get_action_history,         # 读取已执行/待审批的动作历史
        create_email_action,        # 创建 Email 动作
        create_site_message_action, # 创建站内消息动作
        get_product_info,           # 查询商品详情（用于生成个性化内容）
    ],
)
```

### 3.3 Context Model

```python
class EventAnalysisContext(BaseModel):
    """EventAnalysisAgent 专用上下文，与 AgentContext 分离。"""
    shop_name: str
    event_stream: list[ConsumerEvent]  # 当前待分析的事件流（1个或多个）
    customer_id: str | None = None
    customer_email: str | None = None
    customer_interactions: dict | None = None   # 预加载的交互上下文
    action_history: list[dict] = []  # 近期已执行动作
    user_profile: dict | None = None
    shop_settings: ShopSettings | None = None
```

### 3.4 核心 Tools

**get_customer_interactions(customer_id) → dict**
- 从 session 存储（Redis/内存）读取该用户最近的 AgentContext 结构化摘要
- 返回：conversation_stage, collected_needs, current_product_id, recent_topics
- 不读原始聊天记录，只读结构化字段

**get_user_profile(customer_id) → dict**
- 复用现有 `UserProfileStore.get_profile()`

**get_action_history(customer_id, days=7) → list[dict]**
- 查询 action_log 表，返回近期已执行/待审批的动作
- 用途：避免重复触达（如 7 天内已发过弃购邮件则不再发）

**create_email_action(to, subject, body, risk_level) → dict**
- 生成邮件动作并写入 action_log
- risk_level: "low"（自动执行）/ "high"（需审批）
- 低风险：标记 status=approved，可直接发送
- 高风险：标记 status=pending_approval，写入 HITL 队列

**create_site_message_action(customer_id, message_type, content, risk_level) → dict**
- 生成站内消息动作并写入 action_log
- 复用现有 SSE 通道推送给在线用户

**get_product_info(product_id) → dict**
- 复用现有 `ProductSearchClient` 或 `ShopifyClient` 查商品详情
- 用于生成个性化邮件内容

### 3.5 动态 Instructions 核心逻辑

```
## 核心原则：分析行为流，不是反应单事件

你收到的是一个事件流（event stream），代表一个消费者在一段时间内的行为序列。
你必须理解这个序列中的行为模式，而非孤立地看每个事件。

## 决策流程

1. **分析事件流**：理解消费者的行为模式
   - 识别行为阶段：浏览 → 加购 → 结算 → 弃购/成交
   - 识别行为信号：反复查看同一商品=犹豫；加购后未结算=价格敏感
   - 识别意图强度：走到结算再弃购 > 只是浏览

2. **评估是否需要主动触达**
   - 不是每个事件流都需要动作。纯浏览（1-2个 page_view）通常不需要。
   - 关键判断：消费者的意图强度是否足以 warrant 主动触达？
   - 必须检查 action_history：同一用户同类型动作 7 天内不重复。
   - 如果用户正在 Chatbot 对话中（session 活跃），优先通过站内消息而非 Email。

3. **选择最优动作**：单动作优先，一次分析最多产出一个动作
   - 你必须在多个候选动作中选择最优的一个
   - 如果用户当前在线（session 活跃），优先选站内消息（实时性强）
   - 如果用户离线，选 Email（异步触达）
   - 高意图弃购（add_to_cart → checkout → abandoned）→ 弃购挽回
   - 犹豫期（同商品反复 product_view）→ 折扣/库存提醒
   - 流失风险（session_end 无加购）→ 引导回访
   - 成交后（order_created）→ 交叉销售
   - 搜索无果（search + result_count=0）→ 推荐相似商品

4. **生成内容**：动作的个性化内容
   - 必须参考用户画像和 Chatbot 交互历史
   - 必须参考已执行动作历史，避免重复或矛盾
   - 邮件内容必须包含：个性化称呼、相关产品、CTA
   - 站内消息要简洁，不超过 2 句话 + 1 个 CTA

5. **风险分级**：
   - low risk（自动执行）：弃购提醒、新品通知、交叉销售、库存提醒
   - high risk（需审批）：折扣 >20%、退换货主动提议、首次给新用户发邮件

6. **执行**：调用对应 tool 创建动作
```

---

## 4. 数据模型

### 4.1 action_log 表（SQLite）

```sql
CREATE TABLE IF NOT EXISTS action_log (
    action_id TEXT PRIMARY KEY,
    shop_name TEXT NOT NULL,
    customer_id TEXT,
    customer_email TEXT,
    trigger_event_ids TEXT NOT NULL,  -- JSON array: 触发此动作的事件流 ID 列表
    trigger_event_types TEXT NOT NULL, -- JSON array: 触发事件类型列表
    action_type TEXT NOT NULL,        -- 'email' | 'site_message'
    action_content TEXT NOT NULL,     -- JSON: {subject, body, ...}
    risk_level TEXT NOT NULL,         -- 'low' | 'high'
    status TEXT NOT NULL,             -- 'pending_approval' | 'approved' | 'sent' | 'rejected'
    created_at TEXT DEFAULT (datetime('now')),
    approved_at TEXT,
    sent_at TEXT
);

CREATE INDEX idx_action_log_customer ON action_log(customer_id, created_at);
CREATE INDEX idx_action_log_status ON action_log(shop_name, status);
```

注意：`trigger_event_ids` 是数组，因为一个动作可能由事件流中多个事件共同触发。

---

## 5. API 端点

### 5.1 事件流摄入

```
POST /events/analyze
Body: ConsumerEventStream
Response: EventAnalysisResponse
```

```python
class EventAnalysisResponse(BaseModel):
    shop_name: str
    customer_id: str | None
    analysis_summary: str          # Agent 行为分析摘要，如"用户浏览3次同商品后弃购，意图强度高"
    action: Action | None          # 单动作优先，最多 1 个；无动作时为 None
    skipped_reason: str | None     # 跳过原因，如 "duplicate_action_7d", "low_intent", "active_session"

class Action(BaseModel):
    action_id: str
    action_type: Literal["email", "site_message"]
    action_content: dict           # 具体内容
    # email: {to, subject, body}
    # site_message: {message_type, title, body, cta_url}
    risk_level: Literal["low", "high"]
    status: Literal["approved", "pending_approval"]
    trigger_events: list[str]      # 触发此动作的事件 ID 列表
```

**设计约束：单动作优先**
- 一次事件流分析最多产出一个动作
- Agent 需在多个候选动作中选择最优的一个
- 选择优先级：Email（异步触达，适合离线用户）> 站内消息（实时触达，适合在线用户）
- 如果用户当前在线（session 活跃），优先选站内消息；否则选 Email

关键：API 接收的是整个事件流，不是单个事件。上游负责：
1. 采集并规范化前端事件
2. 按用户 + 时序组装成 ConsumerEventStream
3. 在合适的时机（用户离开结算页、session 结束等）调用此 API

### 5.2 审批管理（复用 HITL 模式）

```
GET  /actions/pending?shop_name=xxx       # 列出待审批动作
POST /actions/{action_id}/approve         # 审批通过 → 触发实际发送
POST /actions/{action_id}/reject          # 审批拒绝
```

### 5.3 动作历史查询

```
GET /actions/history?customer_id=xxx&days=7   # 查询某用户的动作历史
```

---

## 6. 与现有 Agent 协同

### 6.1 EventAnalysisAgent → SalesAgent 方向

EventAnalysisAgent 每次执行动作后写入 action_log。SalesAgent 在新对话开始时，通过一个新 tool 读取：

```python
# 新增 tool: get_customer_outreach_history
# 查询 action_log，返回该用户近期收到的主动触达
# SalesAgent instructions 中加入：
# "如果用户提到收到了你的邮件/消息，查看 action_history 了解已发送内容"
```

### 6.2 SalesAgent → EventAnalysisAgent 方向

SalesAgent 不需要调用 EventAnalysisAgent。它产生的对话上下文（collected_needs、current_product_id 等）已通过 AgentContext 持久化在 session 中，EventAnalysisAgent 通过 `get_customer_interactions` tool 直接读取，零 LLM 成本。

### 6.3 数据流向

```
SalesAgent/ServiceAgent 对话
    ↓ (AgentContext 持久化到 session)
EventAnalysisAgent.get_customer_interactions() 读取
    ↓ (基于上下文做决策)
EventAnalysisAgent.create_email_action() / create_site_message_action()
    ↓ (写入 action_log)
SalesAgent get_customer_outreach_history() 读取
    ↓ (用户回聊时 SalesAgent 知道已发过什么)
形成闭环
```

---

## 7. 文件变更清单

### 新增文件

| 文件 | 用途 |
|---|---|
| `src/agents/event_analysis_agent.py` | Agent 定义 + 动态 instructions |
| `src/agents/event_analysis_context.py` | EventAnalysisContext + ConsumerEvent + ConsumerEventStream models |
| `src/tools/event_analysis/__init__.py` | Package |
| `src/tools/event_analysis/get_customer_interactions.py` | 读取用户交互上下文 |
| `src/tools/event_analysis/get_user_profile.py` | 读取用户画像（封装现有 store） |
| `src/tools/event_analysis/get_action_history.py` | 读取动作历史 |
| `src/tools/event_analysis/create_email_action.py` | 创建 Email 动作 |
| `src/tools/event_analysis/create_site_message_action.py` | 创建站内消息动作 |
| `src/tools/event_analysis/get_product_info.py` | 查询商品详情 |
| `src/external/action_log_store.py` | ActionLog 持久化（SQLite） |
| `src/external/email_sender.py` | Email 发送客户端（SMTP 或第三方 API） |
| `src/api/event_routes.py` | /events/analyze + /actions/* 端点 |
| `src/tools/get_customer_outreach_history.py` | SalesAgent 读取触达历史 |

### 修改文件

| 文件 | 变更 |
|---|---|
| `src/api/schemas.py` | 新增 ConsumerEvent, ConsumerEventStream, ActionResponse 等 schema |
| `src/api/app.py` | 挂载 event_routes |
| `src/agents/sales_agent.py` | tools 列表加入 `get_customer_outreach_history`，instructions 加入协同提示 |

---

## 8. 验证方案

1. **单元测试**：每个 tool 的输入/输出，ActionLogStore 的 CRUD，ConsumerEventStream 校验
2. **集成测试**：发送 ConsumerEventStream → Agent 运行 → action_log 记录正确
3. **E2E 测试**：
   - 发送 `add_to_cart → checkout_started → checkout_abandoned` 事件流 → Agent 生成弃购挽回邮件 → action_log 记录为 approved（低风险）
   - 发送 `checkout_abandoned`（含 >20% 折扣内容）→ action_log 记录为 pending_approval
   - 发送 `product_view → product_view → product_view`（同商品）→ 站内消息推送折扣
   - 同一用户 7 天内第二个同类事件流 → Agent 跳过（不重复触达）
   - SalesAgent 对话中查 action_history → 正确展示已发邮件内容
4. **手动验证**：启动服务，curl 发送事件流，检查 action_log DB 记录 + 邮件是否发出
