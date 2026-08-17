# AI Chatbot 前端对接指南

> 面向前端开发者 | 2026-06

---

## 1. 概览

AI Chatbot 是 Shopify 独立站的 AI 销售与客服系统，前端通过 **SSE (Server-Sent Events)** 与后端实时交互。你的核心工作是：

1. 发送用户消息 → 接收 SSE 流式响应
2. 根据不同 SSE 事件类型渲染对应的 UI 组件
3. 在特定场景（加购、结账）中调用 Shopify Cart API 并回写状态

### 1.1 交互模型

```
┌──────────┐  POST /chat   ┌──────────┐  SSE stream   ┌──────────┐
│  前端     │ ────────────▶ │ AI 服务   │ ────────────▶ │  前端     │
│  Chat UI  │               │ FastAPI   │               │  渲染事件  │
└──────────┘               └──────────┘               └──────────┘
     │                            │
     │  POST /chat/sync-cart      │
     │  POST /chat/approve        │
     └───────────────────────────▶┘
```

---

## 2. HTTP 接口

### 2.1 `POST /chat` — 发送消息（核心接口）

前端发送用户消息，后端返回 SSE 流式响应。

**Request:**

```json
POST /chat
Content-Type: application/json

{
  "message": "I'm looking for a red dress",
  "session_id": "abc-123",
  "shop_name": "my-store",
  "customer_id": "cust_456",
  "customer_email": "user@example.com",
  "language": "en"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `message` | string | 是 | 用户消息 |
| `session_id` | string | 是 | 会话 ID，前端生成并维护，同一会话保持一致 |
| `shop_name` | string | 是 | 店铺标识 |
| `customer_id` | string | 否 | 客户 ID |
| `customer_email` | string | 否 | 客户邮箱 |
| `language` | string | 否 | 语言，默认 `"en"`，可选 `"zh"` |

**Response:** `Content-Type: text/event-stream`，见下方 SSE 事件说明。


### 2.2 `GET /chat/{session_id}/history` — 获取对话历史

**Response (200):**

```json
{
  "session_id": "abc-123",
  "messages": [
    {"role": "user", "content": "I want a red dress"},
    {"role": "assistant", "content": "I found some great options..."}
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `session_id` | string | 会话 ID |
| `messages` | ChatMessage[] | 消息列表 |

**ChatMessage:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `role` | string | `"user"` 或 `"assistant"` |
| `content` | string | 消息文本 |

### 2.3 `GET /health` — 健康检查

**Response (200):**

```json
{"status": "ok"}
```

---

## 3. SSE 事件流

### 3.1 SSE 格式

所有 SSE 事件遵循统一格式：

```
event: <event_type>
data: <json_payload>

```

前端使用 `EventSource` 或 `fetch + ReadableStream` 解析。每个 `data:` 后是 JSON 对象。

### 3.2 事件总览

| # | event | 触发时机 | 前端动作 |
|---|-------|---------|---------|
| 1 | `text` | LLM 逐 token 生成 | 拼接 token，渲染打字机效果 |
| 2 | `message` | Agent 完成一条回复 | 显示完整消息气泡（含 agent 名称） |
| 3 | `tool_call` | AI 调用工具前 | 展示 loading 状态（如"正在搜索商品..."） |
| 4 | `tool_result` | 工具返回结果 | 可忽略，结构化数据由对应的 card 事件提供 |
| 5 | `product_cards` | Agent 回复中提及了商品 | 渲染商品卡片列表 |
| 6 | `add_to_cart` | AI 调用 add_to_cart tool | 渲染加购 UI，执行 Shopify Cart API |
| 7 | `checkout` | AI 调用 checkout tool | 执行结算流程 |
| 8 | `discount_card` | 查询到优惠信息 | 渲染折扣/促销卡片 |
| 9 | `review_card` | 查询到商品评价 | 渲染评价卡片 |
| 10 | `bundle_card` | 查询到捆绑优惠 | 渲染套餐卡片 |
| 11 | `variant_selector` | 产品有多个规格 | 渲染颜色/尺码选择器 |
| 12 | `handoff` | Agent 间转接 | 显示转接提示 |
| 13 | `human_handoff` | 请求人工客服 | 显示转人工提示 |
| 14 | `checkout_summary` | checkout HITL 暂停 | 渲染购物车确认卡片 |
| 15 | `approval_required` | 需用户确认 (HITL) | 通知哪个工具需要审批 |
| 16 | `done` | 流结束 | 关闭 loading |
| 17 | `error` | 流异常 | 显示错误提示 |

---

## 4. SSE 事件详细说明

### 4.1 `text` — 逐 token 输出（打字机效果）

```
event: text
data: {"token": "Hello"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `token` | string | 单个 token 片段，前端需追加拼接 |

**渲染方式：** 持续追加 `token` 到当前消息气泡，实现打字机效果。

### 4.2 `message` — Agent 完整消息

```
event: message
data: {"agent": "SalesAgent", "text": "I recommend the Red Dress..."}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `agent` | string | 回复的 Agent：`SalesAgent` 或 `ServiceAgent` |
| `text` | string | 完整消息文本（产品 ID 已自动清除） |

**注意：** `message` 在 `text` 流之后发出。建议用 `text` 做增量渲染，收到 `message` 时做最终替换以确保内容一致。

### 4.3 `tool_call` — 工具调用开始

```
event: tool_call
data: {"tool": "product_search", "status": "calling"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `tool` | string | 工具名称 |s
| `status` | string | 固定 `"calling"` |

**常见工具名及对应 loading 提示：**

| tool | 建议 loading 文案 |
|------|------------------|
| `product_search` | 正在搜索商品... |
| `best_seller` | 正在查找热销商品... |
| `discount_query` | 正在查询优惠... |
| `bundle_query` | 正在查询套餐... |
| `review_query` | 正在查看评价... |
| `add_to_cart` | 正在加入购物车... |
| `checkout` | 正在准备结算... |
| `transfer_to_human` | 正在转接人工客服... |
| `transfer_to_sales_agent` | 正在转接销售顾问... |
| `transfer_to_service_agent` | 正在转接售后服务... |

### 4.4 `tool_result` — 工具返回

```
event: tool_result
data: {"output": "{\"found\": true, ...}"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `output` | string | 工具返回的原始输出（截断到 500 字符） |

**前端通常不需要解析此字段**，结构化数据通过对应的 card 事件获取。

### 4.5 `product_cards` — 商品卡片

SalesAgent 在文本回复中提到商品时，SSE 独立发射此事件供渲染。

```
event: product_cards
data: {
  "cards": [
    {
      "product_id": "gid://shopify/Product/7894798729285",
      "title": "Red Dress",
      "currency": "USD",
      "image_url": "https://cdn.shopify.com/...",
      "vendor": "Brand Name",
      "handle": "red-dress",
      "product_type": "Dresses",
      "description": "A beautiful red dress...",
      "variants": [
        {
          "variant_id": "gid://shopify/ProductVariant/123",
          "title": "Small / Red",
          "price": "49.99",
          "sku": "RD-S",
          "inventoryQuantity": 10,
          "in_stock": true
        }
      ]
    }
  ]
}
```

**ProductCard 结构：**

| 字段 | 类型 | 说明 |
|------|------|------|
| `product_id` | string | Shopify GID |
| `title` | string | 商品名称 |
| `currency` | string | 货币代码，默认 `"USD"` |
| `image_url` | string \| null | 商品主图 |
| `vendor` | string \| null | 品牌 |
| `handle` | string \| null | URL handle |
| `product_type` | string \| null | 商品类型 |
| `description` | string \| null | 商品描述 |
| `variants` | Variant[] | SKU 列表 |

**Variant 结构：**

| 字段 | 类型 | 说明 |
|------|------|------|
| `variant_id` | string | Shopify Variant GID |
| `title` | string | 规格名称（如 "Small / Red"） |
| `price` | string | 价格 |
| `sku` | string \| null | SKU 编码 |
| `inventoryQuantity` | int | 库存数量 |
| `in_stock` | bool | 是否有库存 |

### 4.6 `add_to_cart` — 加购意图 + 商品卡渲染数据

AI 调用 `add_to_cart` tool 后，SSE 发射此事件。**data 是数组**，支持单件和批量场景。每个元素包含加购 intent 和内嵌的 `product_card` 渲染数据。

**单件加购：**

```
event: add_to_cart
data: [
  {
    "product_id": "gid://shopify/Product/7894798729285",
    "selected_variant_id": "gid://shopify/ProductVariant/123",
    "quantity": 1,
    "product_card": {
      "product_id": "gid://shopify/Product/7894798729285",
      "title": "Red Dress",
      "currency": "USD",
      "image_url": "https://cdn.shopify.com/...",
      "vendor": "Brand Name",
      "handle": "red-dress",
      "product_type": "Dresses",
      "description": "A beautiful red dress...",
      "variants": [
        {
          "variant_id": "gid://shopify/ProductVariant/123",
          "title": "Small / Red",
          "price": "49.99",
          "sku": "RD-S",
          "inventoryQuantity": 10,
          "in_stock": true
        }
      ]
    }
  }
]
```

**批量加购：**

```
event: add_to_cart
data: [
  {"product_id": "gid://.../Product/100", "selected_variant_id": null, "quantity": 1, "product_card": {...}},
  {"product_id": "gid://.../Product/200", "selected_variant_id": "gid://.../ProductVariant/222", "quantity": 2, "product_card": {...}}
]
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `product_id` | string | Shopify Product GID，**必填** |
| `selected_variant_id` | string \| null | 已选定变体时为 GID；**null 表示需前端展示变体选择器** |
| `quantity` | int | 加购数量，默认 1 |
| `product_card` | object \| null | 商品卡渲染数据（session 历史截断时可能为 null） |

**容错：** 若 `product_card` 为 null，前端已有 `product_id`，可主动 fallback 查询。

### 4.7 `checkout` — 结算意图信号

```
event: checkout
data: {"discount_code": "SUMMER20"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `discount_code` | string \| null | AI 传入的折扣码（如有） |

**注意：** 不含 `cart_id`、`cart_items`。前端自己管理 cart 状态，收到信号后调 `cartQuery` 获取最新数据。

### 4.8 `discount_card` — 折扣/促销卡片

```
event: discount_card
data: {
  "discounts": [
    {
      "title": "Summer Sale 20% Off",
      "summary": "Get 20% off on all summer items",
      "discount_type": "percentage",
      "discount_value": "20%",
      "applies_to": "all",
      "codes": ["SUMMER20"],
      "ends_at": "2026-07-31T23:59:59Z"
    }
  ]
}
```

**Discount 结构：**

| 字段 | 类型 | 说明 |
|------|------|------|
| `title` | string | 优惠标题 |
| `summary` | string | 优惠摘要 |
| `discount_type` | string | `"percentage"` / `"fixed_amount"` 等 |
| `discount_value` | string | 折扣值（如 `"20%"`, `"$10"`） |
| `applies_to` | string | `"all"` / `"products"` / `"collections"` / `"variants"` |
| `codes` | string[] | 优惠码列表（自动折扣时为空） |
| `ends_at` | string \| null | 过期时间 (ISO 8601) |


### 4.12 `handoff` — Agent 转接

```
event: handoff
data: {"from": "SalesAgent", "to": "ServiceAgent"}
```

**渲染方式：** 显示提示如 "正在为您转接售后客服..."。

### 4.13 `human_handoff` — 转人工客服

```
event: human_handoff
data: {
  "session_id": "abc-123",
  "customer_id": "cust_456",
  "shop_name": "my-store",
  "reason": "complex return dispute",
  "urgency": "normal",
  "summary": "Customer wants to return a damaged item...",
  "requested_at": 1717948800.0
}
```

**渲染方式：** 显示 "正在为您转接人工客服，请稍候..."。

### 4.14 `checkout_summary` — 购物车确认（HITL 配套）

```
event: checkout_summary
data: {
  "cart_id": "gid://shopify/Cart/xxx",
  "items": [
    {
      "line_id": "gid://shopify/CartLine/1",
      "variant_id": "gid://shopify/ProductVariant/123",
      "variant_title": "Small",
      "product_title": "T-Shirt",
      "quantity": 2,
      "price": "29.99",
      "currency": "USD"
    }
  ],
  "discount_code": "SUMMER20"
}
```

**渲染方式：** 渲染购物车确认卡片，展示待结账商品列表。用户确认后调用 `/chat/approve`。


## 5. 核心交互流程

### 5.1 商品搜索与推荐

```
前端                        AI 服务
 │                              │
 │  POST /chat                  │
 │  {message: "red dress"}      │
 │ ────────────────────────────▶│
 │                              │
 │  ◀── event: tool_call        │  {"tool": "product_search", "status": "calling"}
 │  ◀── event: text (多次)      │  {"token": "I found"} ... {"token": "some"}
 │  ◀── event: message          │  {"agent": "SalesAgent", "text": "I found some great options..."}
 │  ◀── event: product_cards    │  {"cards": [{...}, {...}]}
 │  ◀── event: done             │  {}
```

**前端渲染：**
1. 收到 `tool_call` → 显示 "正在搜索商品..."
2. 收到 `text` 流 → 打字机效果渲染 AI 回复
3. 收到 `message` → 替换为完整消息
4. 收到 `product_cards` → 在消息下方渲染商品卡片列表
5. 收到 `done` → 关闭 loading

### 5.2 加购流程

```
前端                        AI 服务                        Shopify
 │                              │                              │
 │  POST /chat                  │                              │
 │  {message: "我要买这个"}      │                              │
 │ ────────────────────────────▶│                              │
 │                              │                              │
 │  ◀── event: tool_call        │  (add_to_cart, calling)      │
 │  ◀── event: tool_result      │                              │
 │  ◀── event: add_to_cart      │  [items array]               │
 │  ◀── event: message          │  "好的，我帮您加入购物车"      │
 │  ◀── event: done             │                              │
 │                              │                              │
 │  ── 判断 selected_variant_id ──────────────────────────────│
 │                              │                              │
 │  [非空] 直接加购：            │                              │
 │  ── cartCreate/cartLinesAdd ───────────────────────────────▶│
 │  ◀── cart result ─────────────────────────────────────────│
 │  ── POST /chat/sync-cart ──▶│                              │
 │                              │                              │
 │  [null] 需选变体：            │                              │
 │  ── 渲染变体选择器            │                              │
 │  ── 用户选择后                │                              │
 │  ── cartCreate/cartLinesAdd ──────────────────────────────▶│
 │  ◀── cart result ────────────────────────────────────────│
 │  ── POST /chat/sync-cart ──▶│                              │
 │  ── POST /chat ────────────▶│  (发送: "我选好了 Red/S")     │
 │  ◀── event: message          │  "好的，需要帮您结账吗？"     │
 │  ◀── event: done             │                              │
```

**关键区分：**

| selected_variant_id | 前端行为 | 是否需再发消息给 AI |
|---------------------|---------|-------------------|
| 非 null（单变体） | 直接调 Shopify Cart API + sync-cart | 不需要 |
| null（多变体） | 渲染变体选择器 → 用户选择 → Shopify Cart API + sync-cart → **发送用户消息通知 AI** | **需要** |

### 5.3 结算流程

```
前端                        AI 服务                        Shopify
 │                              │                              │
 │  POST /chat                  │                              │
 │  {message: "结账"}           │                              │
 │ ────────────────────────────▶│                              │
 │                              │                              │
 │  ◀── event: tool_call        │  (checkout, calling)         │
 │  ◀── event: tool_result      │                              │
 │  ◀── event: checkout         │  {"discount_code": "SUMMER20"}│
 │  ◀── event: message          │  "正在为您准备结算"           │
 │  ◀── event: done             │                              │
 │                              │                              │
 │  ── 有 discount_code?        │                              │
 │  ── cartDiscountCodesUpdate ──────────────────────────────▶│
 │  ◀── discount applied ───────────────────────────────────│
 │                              │                              │
 │  ── cartQuery ───────────────────────────────────────────▶│
 │  ◀── cart + checkout URL ────────────────────────────────│
 │  ── 渲染结算确认对话框       │                              │
 │  ── 用户确认 → 跳转 checkout URL                           │
```

---

## 6. 前端需要调用的 Shopify Storefront API

| 步骤 | API | 说明 |
|------|-----|------|
| 首次加购 | `cartCreate` | 创建 Cart 并添加 line item |
| 再次加购 | `cartLinesAdd` | 向已有 Cart 添加 line item |
| 应用折扣 | `cartDiscountCodesUpdate` | 将 discount_code 应用到 Cart |
| 获取 Cart | `cartQuery` | 获取最新 Cart 状态 + checkout URL |

---

## 7. 前端 SSE 接入代码示例

```javascript
async function sendMessage(message, sessionId, shopName) {
  const response = await fetch('/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message,
      session_id: sessionId,
      shop_name: shopName,
    }),
  });

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop(); // 保留未完成的行

    let currentEvent = null;
    for (const line of lines) {
      if (line.startsWith('event: ')) {
        currentEvent = line.slice(7).trim();
      } else if (line.startsWith('data: ') && currentEvent) {
        const data = JSON.parse(line.slice(6));
        handleSSEEvent(currentEvent, data);
        currentEvent = null;
      }
    }
  }
}

function handleSSEEvent(eventType, data) {
  switch (eventType) {
    case 'text':
      appendTokenToMessage(data.token);
      break;
    case 'message':
      finalizeMessage(data.agent, data.text);
      break;
    case 'tool_call':
      showLoading(data.tool);
      break;
    case 'product_cards':
      renderProductCards(data.cards);
      break;
    case 'add_to_cart':
      handleAddToCart(data);  // data 是数组
      break;
    case 'checkout':
      handleCheckout(data.discount_code);
      break;
    case 'discount_card':
      renderDiscountCards(data.discounts);
      break;
    case 'review_card':
      renderReviewCards(data.reviews);
      break;
    case 'bundle_card':
      renderBundleCards(data.bundles);
      break;
    case 'variant_selector':
      renderVariantSelector(data);
      break;
    case 'handoff':
      showHandoffNotice(data.from, data.to);
      break;
    case 'human_handoff':
      showHumanHandoffNotice(data);
      break;
    case 'approval_required':
      showApprovalUI(data.approval_id, data.tool);
      break;
    case 'done':
      hideLoading();
      if (data.paused) {
        // 等待用户确认后调用 POST /chat/approve
      }
      break;
    case 'error':
      showError(data.message);
      break;
  }
}
```

---

## 8. UI 组件映射建议

| SSE 事件 | UI 组件 | 说明 |
|----------|---------|------|
| `text` | 消息气泡（打字机态） | 逐 token 追加文本 |
| `message` | 消息气泡（最终态） | 替换打字机内容，可显示 agent 名称/头像 |
| `tool_call` | Loading 指示器 | "正在搜索商品..." / "正在查询优惠..." |
| `product_cards` | 商品卡片列表 | 横向滚动或网格，含图片、标题、价格、加购按钮 |
| `add_to_cart` | 商品卡 + 加购 UI | 单变体直接加购；多变体展示选择器 |
| `checkout` | 结算确认 | 折扣应用 → 获取 cart → 显示确认 → 跳转 |
| `discount_card` | 优惠卡片 | 优惠码 + 折扣值 + 过期时间 |
| `review_card` | 评价卡片 | 星级评分 + 评论内容 |
| `bundle_card` | 套餐卡片 | 套餐优惠 + 涉及商品 + 优惠码 |
| `handoff` | 转接提示条 | "正在转接售后客服..." |
| `human_handoff` | 转人工提示 | "正在为您转接人工客服..." |

---

## 9. 常见问题

**Q: 前端加购完成后，需要发用户消息通知 AI 吗？**

| 场景 | 是否需要 |
|------|---------|
| `selected_variant_id` 非 null（单变体） | **不需要**。AI 已回复"好的，我帮您加入购物车" |
| `selected_variant_id` 为 null（多变体） | **需要**。发送如"我选好了 Red/S"，AI 收到后才能感知 cart 更新并引导结账 |

**Q: discount_code 从哪来？**

用户在对话中提到优惠码时，AI 会传入 `discount_code`。前端收到 `checkout` 事件后，用 `cartDiscountCodesUpdate` 应用到 Cart。

**Q: `product_card` 为 null 怎么办？**

session 历史截断时 `product_card` 可能为 null。前端已有 `product_id`，可主动 fallback 查询商品信息。

**Q: HITL 审批流程是怎样的？**

1. AI 调用需审批的工具 → 流暂停
2. 前端收到 `approval_required` + 对应业务数据事件
3. 渲染确认 UI
4. 用户确认/拒绝 → 调用 `POST /chat/approve`
5. 后端恢复对话 → 前端收到新的 SSE 流

**Q: session_id 如何生成和管理？**

前端自行生成唯一 ID（如 UUID），整个对话期间保持一致。同一用户关闭聊天后重新打开应生成新 session_id。

**Q: 会话有效期？**

服务端 session TTL 为 24 小时，超时后 session 丢失，需重新开始对话。

---

## 10. 环境与部署

| 环境 | 服务地址 |
|------|---------|
| 开发 | `http://localhost:9876` |
| 测试 | 按实际部署配置 |
| 生产 | 按实际部署配置 |

**CORS：** 前端跨域请求需后端配置 CORS 中间件。
