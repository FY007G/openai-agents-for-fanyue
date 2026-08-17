# Gateway API 接口文档

**Base URL**: `https://backend.example.com`

**版本**: v1.0

---

## 认证

Gateway 使用 Shopify JWT Session Token 进行认证。

| 标记 | 含义 |
|------|------|
| 🔓 **无需认证** | 请求头无需 `Authorization` |
| 🔒 **需要 JWT** | 请求头必须包含 `Authorization: Bearer <shopify_session_token>` |

JWT 由 Shopify App Bridge 在前端生成，使用 HS256 签名，Gateway 自动从 `dest` 字段提取 `shop_name`。

---

## 1. 健康检查

### `GET /health`

🔓 无需认证

**Response** `200`

```json
{ "status": "ok" }
```

---

## 2. 聊天

### 2.1 `POST /api/chat`

🔓 无需认证

发送消息并接收 SSE 流式响应。

**Request Body**

```json
{
  "message": "hello",
  "session_id": "sess_abc123",
  "shop_name": "your-shop",
  "customer_email": "user@example.com",
  "language": "en"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `message` | string | ✅ | 用户消息 |
| `session_id` | string | ✅ | 会话 ID，前端生成，多轮对话保持一致 |
| `shop_name` | string | ✅ | 店铺名称 |
| `customer_email` | string | ❌ | 客户邮箱 |
| `language` | string | ❌ | 回复语言，默认 `"en"` |

**Response** `200` — `Content-Type: text/event-stream`

SSE 事件流，每个事件格式：

```
event: <event_type>
data: <json>

```

**SSE 事件类型**

| event_type | 说明 | data 格式 |
|------------|------|-----------|
| `text` | 流式文本 token | `{"token": "你", "agent": "SalesAgent"}` |
| `tool_call` | Agent 调用工具 | `{"tool": "product_search", "args": {...}}` |
| `tool_result` | 工具返回结果 | `{"tool": "product_search", "result": {...}}` |
| `message` | 完整 Agent 消息 | `{"agent": "SalesAgent", "text": "完整回复文本"}` |
| `handoff` | Agent 切换 | `{"from": "SalesAgent", "to": "ServiceAgent"}` |
| `product_cards` | 商品卡片 | `{"cards": [{...}]}` |
| `discount_card` | 优惠卡 | `{"discount": {...}}` |
| `add_to_cart` | 加购事件 | `{"variant_id": "...", "product_id": "..."}` |
| `checkout` | 结账事件 | `{"checkout_url": "..."}` |
| `approval_required` | 需人工审批 | `{"approval_id": "...", "tool": "..."}` |
| `done` | 流结束 | `{}` 或 `{"paused": true, "approval_id": "..."}` |
| `error` | 错误 | `{"message": "错误描述"}` |

**前端处理要点**：
- `text` 事件用于逐 token 渲染打字效果
- `message` 事件包含完整回复文本，可用于回溯
- `done` 事件标志流结束，必须检测此事件
- `text`/`done`/`error` 不会被持久化，前端无需存储

---

### 2.2 `GET /api/chat/history`

🔓 无需认证

获取会话聊天历史。

**Query Parameters**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `session_id` | string | ✅ | 会话 ID |
| `shop_name` | string | ✅ | 店铺名称 |
| `limit` | int | ❌ | 返回条数，默认 50 |
| `offset` | int | ❌ | 偏移量，默认 0 |

**Response** `200`

```json
{
  "session_id": "sess_abc123",
  "messages": [
    {
      "role": "user",
      "content": "hello",
      "agent_name": null,
      "tool_name": null,
      "created_at": "2026-06-18T10:00:00"
    },
    {
      "role": "message",
      "content": "{\"agent\": \"SalesAgent\", \"text\": \"Hi there!\"}",
      "agent_name": "SalesAgent",
      "tool_name": null,
      "created_at": "2026-06-18T10:00:02"
    },
    {
      "role": "tool_call",
      "content": "{\"tool\": \"product_search\", \"args\": {...}}",
      "agent_name": null,
      "tool_name": "product_search",
      "created_at": "2026-06-18T10:00:01"
    }
  ]
}
```

**role 取值**

| role | 说明 |
|------|------|
| `user` | 用户消息 |
| `message` | Agent 完整回复 |
| `tool_call` | 工具调用记录 |
| `tool_result` | 工具返回结果 |

注意：`text`、`done`、`error` 类型不会被持久化。

---

### 2.3 `GET /api/chat/sessions`

🔒 需要 JWT

获取店铺的所有聊天会话列表。

**Query Parameters**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `shop_name` | string | ✅ | 店铺名称 |
| `limit` | int | ❌ | 默认 50 |
| `offset` | int | ❌ | 默认 0 |

**Response** `200`

```json
{
  "sessions": [
    {
      "session_id": "sess_abc123",
      "shop_name": "your-shop",
      "last_message_at": "2026-06-18T10:00:02",
      "message_count": 5
    }
  ]
}
```

---

### 2.4 `GET /api/chat/sessions/{session_id}/messages`

🔒 需要 JWT

获取指定会话的消息列表。

**Path Parameters**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `session_id` | string | ✅ | 会话 ID |

**Query Parameters**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `shop_name` | string | ✅ | 店铺名称 |
| `limit` | int | ❌ | 默认 200 |
| `offset` | int | ❌ | 默认 0 |

**Response** `200` — 格式同 2.2 `ChatHistoryResponse`

---

### 2.5 `POST /api/chat/approve`

🔓 无需认证

审批 HITL (Human-in-the-loop) 工具调用。

**Request Body**

```json
{
  "approval_id": "uuid-string",
  "session_id": "sess_abc123",
  "shop_name": "your-shop",
  "decision": "approve",
  "rejection_reason": null,
  "tool_output": null
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `approval_id` | string | ✅ | `approval_required` 事件返回的 ID |
| `session_id` | string | ✅ | 会话 ID |
| `shop_name` | string | ✅ | 店铺名称 |
| `decision` | string | ✅ | `"approve"` 或 `"reject"` |
| `rejection_reason` | string | ❌ | 拒绝原因 |
| `tool_output` | object | ❌ | 审批通过时的工具输出覆盖 |

**Response** `200` — 返回格式同 chat 接口的 SSE 流

---

### 2.6 `POST /api/chat/sync-cart`

🔓 无需认证

前端执行 Shopify Cart API 后同步购物车状态到会话。

**Request Body**

```json
{
  "session_id": "sess_abc123",
  "shop_name": "your-shop",
  "cart_id": "cart_789",
  "cart_items": [{"product_id": "prod_123", "variant_id": "var_456", "quantity": 1}],
  "variant_id": "var_456"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `session_id` | string | ✅ | 会话 ID |
| `shop_name` | string | ✅ | 店铺名称 |
| `cart_id` | string | ✅ | 购物车 ID |
| `cart_items` | array | ❌ | 购物车商品列表 |
| `variant_id` | string | ❌ | 当前操作的商品变体 ID |

**Response** `200`

```json
{ "status": "ok" }
```

---

## 3. 事件分析 (Event Analysis)

### 3.1 `POST /api/events/analyze`

🔓 无需认证

提交消费者行为事件流，Gateway 持久化后转发给 EventAnalysisAgent 推理，返回分析结果和行动建议。

**Request Body**

```json
{
  "shop_name": "your-shop",
  "customer_id": "cust_12345",
  "customer_email": "user@example.com",
  "session_id": "sess_abc123",
  "events": [
    {
      "event_id": "evt_001",
      "event_type": "product_view",
      "timestamp": "2026-06-18T10:00:00Z",
      "payload": {"product_id": "prod_123", "title": "Summer Dress"}
    },
    {
      "event_id": "evt_002",
      "event_type": "add_to_cart",
      "timestamp": "2026-06-18T10:01:00Z",
      "payload": {"product_id": "prod_123", "variant_id": "var_456"}
    },
    {
      "event_id": "evt_003",
      "event_type": "checkout_abandoned",
      "timestamp": "2026-06-18T10:05:00Z",
      "payload": {"cart_id": "cart_789"}
    }
  ],
  "stream_trigger": "checkout_abandoned"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `shop_name` | string | ✅ | 店铺名称 |
| `customer_id` | string | ❌ | 客户 ID |
| `customer_email` | string | ❌ | 客户邮箱 |
| `session_id` | string | ❌ | 关联的聊天会话 ID（判断用户是否在线） |
| `events` | array | ✅ | 事件列表，至少 1 个 |
| `stream_trigger` | string | ❌ | 触发原因：`checkout_abandoned`、`session_end`、`batch_analysis` |

**ConsumerEvent 字段**

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `event_id` | string | ✅ | 事件唯一 ID，用于幂等去重 |
| `event_type` | string | ✅ | 事件类型 |
| `timestamp` | string | ✅ | ISO 8601 时间戳 |
| `payload` | object | ❌ | 事件详情 |

**常见 event_type**

| event_type | 说明 |
|------------|------|
| `page_view` | 页面浏览 |
| `product_view` | 商品详情浏览 |
| `add_to_cart` | 加入购物车 |
| `checkout_started` | 开始结账 |
| `checkout_abandoned` | 放弃结账 |
| `cart_abandoned` | 放弃购物车 |
| `order_created` | 订单创建 |
| `session_end` | 会话结束 |

**Response** `200`

有行动建议时：

```json
{
  "shop_name": "your-shop",
  "customer_id": "cust_12345",
  "analysis_summary": "用户浏览商品后弃购，意图强度高，建议发送挽回邮件",
  "action": {
    "action_id": "uuid-string",
    "action_type": "email",
    "action_content": {
      "to": "user@example.com",
      "subject": "Your cart is waiting",
      "body": "..."
    },
    "risk_level": "low",
    "status": "approved",
    "trigger_events": ["evt_001", "evt_002", "evt_003"]
  },
  "skipped_reason": null
}
```

无需行动时：

```json
{
  "shop_name": "your-shop",
  "customer_id": "cust_12345",
  "analysis_summary": "用户仅浏览，意图不足",
  "action": null,
  "skipped_reason": "low_intent"
}
```

**action_type 取值**

| 值 | 说明 |
|----|------|
| `email` | 邮件触达 |
| `site_message` | 站内消息推送 |

**risk_level 取值**

| 值 | 说明 |
|----|------|
| `low` | 低风险，自动批准 |
| `high` | 高风险，需商家审批（`status` 为 `pending_approval`） |

**skipped_reason 取值**

| 值 | 说明 |
|----|------|
| `low_intent` | 用户意图不足 |
| `duplicate_action_7d` | 7 天内已有相同类型触达 |
| `active_session` | 用户有活跃会话（由 site_message 处理） |
| `other` | 其他原因 |

**Error Responses**

| 状态码 | 说明 |
|--------|------|
| `400` | 事件列表为空 |
| `502` | Agent 服务不可达 |

---

### 3.2 `GET /api/events/actions/pending`

🔓 无需认证

获取店铺的待审批行动列表。

**Query Parameters**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `shop_name` | string | ✅ | 店铺名称 |

**Response** `200`

```json
{
  "shop_name": "your-shop",
  "actions": [
    {
      "action_id": "uuid-string",
      "shop_name": "your-shop",
      "customer_id": "cust_12345",
      "customer_email": "user@example.com",
      "trigger_event_ids": ["evt_001", "evt_002"],
      "trigger_event_types": ["product_view", "add_to_cart"],
      "action_type": "email",
      "action_content": {"to": "...", "subject": "...", "body": "..."},
      "risk_level": "high",
      "status": "pending_approval",
      "created_at": "2026-06-18T10:00:00",
      "approved_at": null,
      "sent_at": null
    }
  ],
  "count": 1
}
```

---

### 3.3 `POST /api/events/actions/{action_id}/approve`

🔓 无需认证

批准一个待审批的行动，触发实际执行（发送邮件或推送站内消息）。

**Path Parameters**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `action_id` | string | ✅ | 行动 ID |

**Request Body**

```json
{
  "shop_name": "your-shop",
  "decision": "approve"
}
```

**Response** `200`

```json
{
  "action_id": "uuid-string",
  "status": "approved_and_executed",
  "record": { ... }
}
```

**Error Responses**

| 状态码 | 说明 |
|--------|------|
| `404` | 行动不存在或不在 `pending_approval` 状态 |

---

### 3.4 `POST /api/events/actions/{action_id}/reject`

🔓 无需认证

拒绝一个待审批的行动。

**Path Parameters**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `action_id` | string | ✅ | 行动 ID |

**Request Body**

```json
{
  "shop_name": "your-shop",
  "decision": "reject"
}
```

**Response** `200`

```json
{
  "action_id": "uuid-string",
  "status": "rejected",
  "record": { ... }
}
```

**Error Responses**

| 状态码 | 说明 |
|--------|------|
| `404` | 行动不存在或不在 `pending_approval` 状态 |

---

### 3.5 `GET /api/events/actions/history`

🔓 无需认证

查询客户的行动历史记录。

**Query Parameters**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `customer_id` | string | ❌* | 客户 ID |
| `customer_email` | string | ❌* | 客户邮箱 |
| `shop_name` | string | ❌ | 店铺名称 |
| `days` | int | ❌ | 回查天数，默认 7 |

*`customer_id` 和 `customer_email` 至少提供一个。

**Response** `200`

```json
{
  "customer_id": "cust_12345",
  "customer_email": null,
  "actions": [
    {
      "action_id": "uuid-string",
      "action_type": "email",
      "action_content": { ... },
      "risk_level": "low",
      "status": "sent",
      "created_at": "2026-06-18T10:00:00"
    }
  ],
  "count": 1
}
```

**Error Responses**

| 状态码 | 说明 |
|--------|------|
| `400` | 未提供 `customer_id` 或 `customer_email` |

---

## 4. Chatbot 设置

### 4.1 `GET /api/chatbot/setting`

🔒 需要 JWT

获取聊天机器人配置。

**Headers**: `Authorization: Bearer <token>`

**Response** `200`

```json
{
  "persona": "friendly",
  "communication_style": null,
  "bot_name": "My Bot",
  "shop_title": null,
  "is_open": true,
  "is_live_chat_open": false,
  "live_chat_time_ranges": null,
  "timezone": null,
  "welcome_words": "Hi! How can I help?",
  "preset_questions": null,
  "show_greeting_bubble": true,
  "theme": "light",
  "bot_avatar_type": null,
  "bot_avatar_url": null,
  "trigger_icon_url": null,
  "trigger_label": null,
  "trigger_color": null,
  "position": "right",
  "social_media": null,
  "live_chat_name": null,
  "live_chat_avatar": null,
  "enable_email": null,
  "email_address": null
}
```

---

### 4.2 `POST /api/chatbot/setting`

🔒 需要 JWT

保存聊天机器人配置（部分更新，只传需要修改的字段）。

**Headers**: `Authorization: Bearer <token>`

**Request Body**

```json
{
  "bot_name": "My Shop Assistant",
  "persona": "professional",
  "welcome_words": "Welcome! What can I help you with?"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `persona` | string | 人设风格 |
| `communication_style` | string | 沟通风格 |
| `bot_name` | string | 机器人名称 |
| `shop_title` | string | 店铺标题 |
| `is_open` | bool | 是否开启聊天 |
| `is_live_chat_open` | bool | 是否开启人工客服 |
| `live_chat_time_ranges` | object | 人工客服时间段 |
| `timezone` | string | 时区 |
| `welcome_words` | string | 欢迎语 |
| `preset_questions` | array | 预设问题 |
| `show_greeting_bubble` | bool | 显示问候气泡 |
| `theme` | string | 主题 |
| `bot_avatar_type` | string | 头像类型 |
| `bot_avatar_url` | string | 头像 URL |
| `trigger_icon_url` | string | 触发器图标 URL |
| `trigger_label` | string | 触发器文字 |
| `trigger_color` | string | 触发器颜色 |
| `position` | string | 位置（`left` / `right`） |
| `social_media` | array | 社交媒体链接 |
| `live_chat_name` | string | 人工客服名称 |
| `live_chat_avatar` | string | 人工客服头像 |
| `enable_email` | bool | 是否启用邮件 |
| `email_address` | string | 邮件地址 |

**Response** `200` — 返回完整配置，格式同 `GET`

---

## 5. 认证 (Auth)

### 5.1 `POST /api/auth/begin`

🔒 需要 JWT

Shopify OAuth 令牌交换，验证并存储店铺访问令牌。

**Headers**: `Authorization: Bearer <shopify_session_token>`

**Response** `200`

```json
{
  "status": "ok",
  "shop_name": "your-shop",
  "is_new_install": false
}
```

---

### 5.2 `POST /api/auth/uninstalled`

🔓 无需认证

Shopify 卸载回调，标记店铺为非活跃。

**Request Body**

```json
{
  "shop_name": "your-shop"
}
```

**Response** `200`

```json
{ "status": "ok" }
```

---

## 6. 错误响应格式

所有错误响应统一格式：

```json
{ "detail": "错误描述" }
```

| 状态码 | 含义 |
|--------|------|
| `400` | 请求参数错误 |
| `401` | 缺少或无效 JWT |
| `404` | 资源不存在 |
| `502` | 上游 Agent 服务不可达 |
| `500` | 服务器内部错误 |

---

## 7. SSE 连接最佳实践

1. **超时设置**: 建议前端 SSE 连接超时设为 **5 分钟**（Agent 推理可能较慢）
2. **断线重连**: 连接中断时，用 `GET /api/chat/history` 恢复上下文
3. **渲染策略**: `text` 事件逐 token 追加渲染，`message` 事件为完整文本
4. **流结束**: 必须检测 `event: done` 标志流结束，不要依赖连接关闭判断
5. **审批流程**: 收到 `approval_required` 事件时弹出审批 UI，用户操作后调用 `POST /api/chat/approve`

---

## 8. 事件分析集成要点

1. **事件上报时机**: 前端在关键行为节点（弃购、离开页面）上报事件流
2. **事件顺序**: `events` 数组按 `timestamp` 升序排列
3. **幂等性**: `event_id` 用于去重，相同 `event_id` 不会重复触发行动
4. **7 天去重**: 同一客户 7 天内不会收到相同类型的触达
5. **审批流程**: `risk_level=high` 的行动需调用 approve 接口才执行；`risk_level=low` 自动执行
6. **响应延迟**: analyze 接口可能耗时 **30-120 秒**（需 LLM 推理 + 工具调用），前端需设置足够超时
