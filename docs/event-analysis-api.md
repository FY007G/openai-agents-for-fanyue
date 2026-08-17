# EventAnalysisAgent 前后端对接文档


---

## 1. 提交事件流分析

**`POST /events/analyze`**

### Request Body

```jsonc
{
  // 店铺标识
  "shop_name": "my-store.myshopify.com",

  // 消费者标识（二选一，至少填一个）
  "customer_id": "12345",           // 可选
  "customer_email": "user@x.com",   // 可选

  // 关联的聊天会话 ID（可选，用户在线时填写）
  "session_id": "sess_abc",

  // 事件流（至少 1 个事件，按 timestamp 升序）
  "events": [
    {
      "event_id": "evt_001",          // 唯一 ID，幂等去重用
      "event_type": "product_view",   // 事件类型，见下方枚举
      "timestamp": "2026-06-17T10:30:00Z",  // ISO 8601
      "payload": {                    // 事件附加数据
        "product_id": "gid://shopify/Product/7894798729285",
        "product_title": "T-Shirt"
      }
    },
    {
      "event_id": "evt_002",
      "event_type": "add_to_cart",
      "timestamp": "2026-06-17T10:32:00Z",
      "payload": {
        "product_id": "gid://shopify/Product/7894798729285",
        "variant_id": "gid://shopify/ProductVariant/123"
      }
    }
  ],

  // 触发类型（可选）
  "stream_trigger": "checkout_abandoned"  // 见下方枚举
}
```

### `event_type` 常见枚举

| event_type | 含义 | 典型 payload |
|---|---|---|
| `page_view` | 页面浏览 | `{url, referrer}` |
| `product_view` | 商品详情浏览 | `{product_id, product_title}` |
| `add_to_cart` | 加入购物车 | `{product_id, variant_id}` |
| `checkout_started` | 开始结账 | `{cart_id, total}` |
| `checkout_abandoned` | 放弃结账 | `{cart_id, total, products[]}` |
| `cart_abandoned` | 放弃购物车 | `{cart_id, products[]}` |
| `order_created` | 下单成功 | `{order_id, total}` |
| `search` | 搜索 | `{query, result_count}` |
| `session_end` | 会话结束 | `{duration_seconds}` |

### `stream_trigger` 枚举

| 值 | 含义 |
|---|---|
| `checkout_abandoned` | 放弃结账触发 |
| `cart_abandoned` | 放弃购物车触发 |
| `session_end` | 会话结束触发 |
| `batch_analysis` | 定时批量分析 |

### Response Body

```jsonc
{
  "shop_name": "my-store.myshopify.com",
  "customer_id": "12345",

  // Agent 的分析摘要
  "analysis_summary": "用户浏览3次同商品后加入购物车但未结账，意图强度高，创建弃购挽回邮件",

  // Agent 决定执行的触达动作（最多 1 个），可能为 null
  "action": {
    "action_id": "act_abc123",
    "action_type": "email",          // "email" | "site_message"
    "action_content": {
      // 当 action_type = "email":
      "to": "user@x.com",
      "subject": "您的购物车还在等您",
      "body": "Hi，您浏览的 T-Shirt 还在购物车里..."

      // 当 action_type = "site_message":
      // "message_type": "reminder",   // recommendation | reminder | discount | info
      // "title": "购物车提醒",
      // "body": "您有1件商品待结账",
      // "cta_url": "https://xxx/cart"
    },
    "risk_level": "low",             // "low" | "high"
    "status": "approved",            // "approved" | "pending_approval"
    "trigger_events": ["evt_001", "evt_002"]  // 触发此动作的事件 ID
  },

  // 当 Agent 决定不触达时，说明原因
  "skipped_reason": null   // "low_intent" | "duplicate_action_7d" | "active_session" | "other"
}
```

### `skipped_reason` 枚举说明

| 值 | 含义 |
|---|---|
| `low_intent` | 消费者意图强度不足（如仅 1-2 次浏览） |
| `duplicate_action_7d` | 7 天内已有相同类型的触达 |
| `active_session` | 用户正在聊天会话中 |
| `other` | 其他原因（详见 analysis_summary） |

---

## 2. 查询待审批动作

**`GET /actions/pending?shop_name=xxx`**

高危动作（如折扣 >20%、新用户首次邮件）需要商家审批。前端可轮询此接口展示审批列表。

### Response

```jsonc
{
  "shop_name": "my-store.myshopify.com",
  "actions": [
    {
      "action_id": "act_abc123",
      "action_type": "email",
      "action_content": {"to": "user@x.com", "subject": "...", "body": "..."},
      "risk_level": "high",
      "status": "pending_approval",
      "trigger_events": ["evt_001"]
    }
  ],
  "count": 1
}
```

---

## 3. 审批/拒绝动作

### 审批

**`POST /actions/{action_id}/approve`**

```jsonc
// Request
{
  "shop_name": "my-store.myshopify.com",
  "decision": "approve"
}

// Response
{
  "action_id": "act_abc123",
  "status": "approved_and_executed",
  "record": { /* 完整动作记录 */ }
}
```

### 拒绝

**`POST /actions/{action_id}/reject`**

```jsonc
// Request
{
  "shop_name": "my-store.myshopify.com",
  "decision": "reject"
}

// Response
{
  "action_id": "act_abc123",
  "status": "rejected",
  "record": { /* 完整动作记录 */ }
}
```

---

## 4. 查询触达历史

**`GET /actions/history?customer_id=xxx&days=7`**

参数：`customer_id` 或 `customer_email`（必填一个），`shop_name`（可选），`days`（默认 7）。

```jsonc
{
  "customer_id": "12345",
  "customer_email": null,
  "actions": [
    {
      "action_id": "act_abc123",
      "action_type": "email",
      "action_content": {...},
      "risk_level": "low",
      "status": "approved",
      "trigger_event_ids": ["evt_001"],
      "created_at": "2026-06-17T10:35:00Z"
    }
  ],
  "count": 1
}
```

---

## 前端集成要点

1. **调用时机**：前端在用户行为达到触发条件时（如弃购、会话结束）调用 `/events/analyze`，不需要用户主动操作
2. **同步响应**：该接口返回 JSON（非 SSE），通常耗时 5-15 秒（Agent 需要调用多个工具）
3. **action.status**：`approved` 表示已自动执行（低风险），`pending_approval` 表示需要商家审批
4. **审批流程**：对于 `pending_approval` 的动作，前端展示审批 UI，调用 approve/reject 接口
5. **7 天去重**：Agent 内部自动检查，前端无需额外处理
6. **site_message 投递**：当前 MVP 阶段仅记录日志，SSE 推送能力待后续实现
