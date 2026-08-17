# SSE Events 说明


SSE 格式统一为:

```
event: <event_type>
data: <json_payload>

```

---

## 事件总览

| # | event | 触发时机 | 用途 |
|---|-------|---------|------|
| 1 | `text` | LLM 生成每个 token | 打字机效果，逐 token 渲染 |
| 2 | `message` | Agent 完成一条完整回复 | 显示完整消息气泡（含 agent 名称） |
| 3 | `tool_call` | 调用工具前 | 展示工具调用状态（loading 态） |
| 4 | `tool_result` | 工具返回结果 | 展示工具返回摘要 |
| 5 | `product_cards` | Agent 回复中提及了具体产品 | 渲染产品卡片列表 |
| 6 | `discount_card` | 查询到优惠信息 | 渲染折扣/促销卡片 |
| 7 | `review_card` | 查询到商品评价 | 渲染评价卡片 |
| 8 | `bundle_card` | 查询到捆绑优惠 | 渲染套餐卡片 |
| 9 | `variant_selector` | 产品有多个规格 | 渲染颜色/尺码选择器 |
| 10 | `checkout_card` | 用户确认结账 | 渲染结账跳转按钮 |
| 11 | `handoff` | Agent 间转接 | 显示转接提示 |
| 12 | `human_handoff` | 请求人工客服 | 显示转人工提示 |
| 13 | `checkout_summary` | checkout HITL 暂停 | 渲染购物车确认卡片 |
| 14 | `approval_required` | 需用户确认的操作 (HITL) | 纯信号：通知前端哪个工具需要审批 |
| 15 | `done` | 流结束 | 标记本轮对话完成 |
| 16 | `error` | 流异常 | 显示错误提示 |

---

## 事件详细说明

### 1. `text` — LLM 逐 token 输出

```
event: text
data: {"token": "Hello"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `token` | string | 单个 token 片段，前端需拼接 |

前端用法：持续追加 `token` 到当前消息气泡，实现打字机效果。

---

### 2. `message` — Agent 完整消息

```
event: message
data: {"agent": "SalesAgent", "text": "I recommend the Red Dress..."}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `agent` | string | 回复的 Agent 名称：`SalesAgent` 或 `ServiceAgent` |
| `text` | string | 完整消息文本（产品 ID 已被清除） |

注意：`message` 事件在 `text` 流之后发出，代表该条回复的最终完整内容。前端可用 `text` 做增量渲染，也可在收到 `message` 时做最终替换以确保内容一致。

---

### 3. `tool_call` — 工具调用开始

```
event: tool_call
data: {"tool": "product_search", "status": "calling"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `tool` | string | 工具名称（见下方工具名列表） |
| `status` | string | 固定为 `"calling"` |

常见工具名: `product_search`, `best_seller`, `discount_query`, `bundle_query`, `review_query`, `checkout`, `add_to_cart`, `transfer_to_human`, `transfer_to_sales_agent`, `transfer_to_service_agent`, `query_shopping_options`, `query_service_info`

前端用法：展示 loading 状态，如 "正在搜索商品..."

---

### 4. `tool_result` — 工具返回结果

```
event: tool_result
data: {"output": "{\"found\": true, ...}"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `output` | string | 工具返回的原始输出（截断到 500 字符） |

前端通常不需要解析此字段，结构化数据通过对应的 card 事件获取。

---

### 5. `product_cards` — 产品卡片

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
      ],
      "variant_colors": ["Red", "Blue"],
      "variant_sizes": ["S", "M", "L"]
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `cards` | ProductCard[] | 仅包含 Agent 在回复中提及的产品，按提及顺序排列 |
| `selected_variant_id` | string \| null | HITL add_to_cart 时已选中的变体 ID |
| `quantity` | int | HITL add_to_cart 时的加购数量（默认 1） |

**ProductCard 结构:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `product_id` | string | Shopify GID |
| `title` | string | 商品名称 |
| `currency` | string | 货币代码，默认 `"USD"` |
| `image_url` | string \| null | 商品主图 |
| `vendor` | string \| null | 品牌/供应商 |
| `handle` | string \| null | URL handle |
| `product_type` | string \| null | 商品类型 |
| `description` | string \| null | 商品描述 |
| `variants` | Variant[] | SKU 列表 |
| `variant_colors` | string[] | 可选颜色列表 |
| `variant_sizes` | string[] | 可选尺码列表 |

**Variant 结构:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `variant_id` | string | Shopify Variant GID |
| `title` | string | 规格名称 (如 "Small / Red") |
| `price` | string | 价格 |
| `sku` | string \| null | SKU 编码 |
| `inventoryQuantity` | int | 库存数量 |
| `in_stock` | bool | 是否有库存 |

---

### 6. `discount_card` — 折扣/促销卡片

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

| 字段 | 类型 | 说明 |
|------|------|------|
| `discounts` | Discount[] | 优惠列表 |

**Discount 结构:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `title` | string | 优惠标题 |
| `summary` | string | 优惠摘要 |
| `discount_type` | string | 折扣类型：`"percentage"` / `"fixed_amount"` 等 |
| `discount_value` | string | 折扣值（如 `"20%"`, `"$10"`） |
| `applies_to` | string | 适用范围：`"all"` / `"products"` / `"collections"` / `"variants"` |
| `codes` | string[] | 优惠码列表（自动折扣时为空） |
| `ends_at` | string \| null | 过期时间 (ISO 8601) |

---

### 7. `review_card` — 商品评价卡片

```
event: review_card
data: {
  "reviews": [
    {
      "product_id": "gid://shopify/Product/7894798729285",
      "rating": 4,
      "author": "Jane D.",
      "title": "Great quality",
      "body": "Fits perfectly and the material is excellent.",
      "date": "2026-05-10T14:30:00Z"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `reviews` | Review[] | 评价列表 |

**Review 结构:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `product_id` | string | 所属商品 ID |
| `rating` | int | 评分 (1-5) |
| `author` | string | 评论者名称 |
| `title` | string | 评论标题 |
| `body` | string | 评论正文 |
| `date` | string | 评论时间 (ISO 8601) |

---

### 8. `bundle_card` — 捆绑优惠卡片

```
event: bundle_card
data: {
  "bundles": [
    {
      "title": "Buy 2 Get 1 Free",
      "summary": "Buy any 2 items and get 1 free",
      "discount_type": "percentage",
      "discount_value": "33%",
      "applies_to": "products",
      "product_ids": ["gid://shopify/Product/100", "gid://shopify/Product/200"],
      "collection_ids": [],
      "codes": ["B2G1"],
      "ends_at": "2026-08-31T23:59:59Z"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `bundles` | Bundle[] | 套餐优惠列表 |

**Bundle 结构:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `title` | string | 套餐标题 |
| `summary` | string | 套餐摘要 |
| `discount_type` | string | 折扣类型 |
| `discount_value` | string | 折扣值 |
| `applies_to` | string | 适用范围：`"products"` / `"variants"` / `"collections"` |
| `product_ids` | string[] | 涉及的商品 ID |
| `collection_ids` | string[] | 涉及的集合 ID |
| `codes` | string[] | 优惠码 |
| `ends_at` | string \| null | 过期时间 |

---

### 9. `variant_selector` — 规格/变体选择器

```
event: variant_selector
data: {
  "product_id": "gid://shopify/Product/7894798729285",
  "colors": ["Red", "Blue", "Black"],
  "sizes": ["S", "M", "L", "XL"],
  "variants": [
    {
      "variant_id": "gid://shopify/ProductVariant/123",
      "title": "Small / Red",
      "price": "49.99",
      "in_stock": true
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `product_id` | string | 商品 ID |
| `colors` | string[] | 可选颜色 |
| `sizes` | string[] | 可选尺码 |
| `variants` | SelectorVariant[] | 所有变体（含价格和库存） |

**SelectorVariant 结构:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `variant_id` | string | 变体 ID |
| `title` | string | 变体名称 |
| `price` | string | 价格 |
| `in_stock` | bool | 是否有库存 |

前端用法：渲染颜色/尺码选择器，用户选择后发送 `add_to_cart` 时携带对应 `variant_id`。

---

### 10. `checkout_card` — 结账卡片

```
event: checkout_card
data: {
  "discount_code": "SUMMER20",
  "checkout_url": "https://shop.myshopify.com/cart/..."
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `discount_code` | string \| null | 应用的优惠码 |
| `checkout_url` | string | Shopify 结账页 URL |

前端用法：渲染「去结账」按钮，点击跳转 `checkout_url`。

---

### 11. `handoff` — Agent 转接

```
event: handoff
data: {"from": "SalesAgent", "to": "ServiceAgent"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `from` | string | 源 Agent 名称 |
| `to` | string | 目标 Agent 名称 |

前端用法：显示提示如 "正在为您转接售后客服..."。

---

### 12. `human_handoff` — 转人工客服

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

| 字段 | 类型 | 说明 |
|------|------|------|
| `session_id` | string | 会话 ID |
| `customer_id` | string | 客户 ID |
| `shop_name` | string | 店铺名称 |
| `reason` | string | 转接原因 |
| `urgency` | string | 紧急程度：`"normal"` / `"urgent"` |
| `summary` | string \| null | 对话摘要 |
| `requested_at` | float | 请求时间戳 (epoch) |

前端用法：显示 "正在为您转接人工客服，请稍候..."。

---

### 13. `checkout_summary` — 购物车确认（checkout HITL 配套事件）

checkout 工具触发 HITL 暂停时，先发射此事件提供购物车数据，再发射 `approval_required` 纯信号。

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

| 字段 | 类型 | 说明 |
|------|------|------|
| `cart_id` | string | Shopify Storefront Cart ID |
| `items` | CartItem[] | 购物车商品列表 |
| `discount_code` | string \| null | 待应用的优惠码 |

**CartItem 结构:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `line_id` | string | 购物车行 ID（用于删除操作） |
| `variant_id` | string | 变体 ID |
| `variant_title` | string | 变体名称 |
| `product_title` | string | 商品名称 |
| `quantity` | int | 数量 |
| `price` | string | 单价 |
| `currency` | string | 货币代码 |

前端用法：渲染购物车确认卡片，展示待结账商品列表。用户可删除商品、修改数量，确认后调用 Shopify API 执行 checkout，再调 `/chat/approve`。

---

### 14. `approval_required` — 需用户确认 (HITL，纯信号)

此事件只通知前端"哪个工具需要审批"，不含业务数据。业务数据由各工具的专属事件提供：
- `add_to_cart` → `product_cards` 事件（含 `quantity`）
- `checkout` → `checkout_summary` 事件（含 `discount_code`）

```
event: approval_required
data: {
  "approval_id": "uuid-xxx",
  "tool": "add_to_cart"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `approval_id` | string | 审批 ID，用于调用 `/chat/approve` |
| `tool` | string | 需要确认的工具名 |

前端用法：收到此事件后，根据 `tool` 字段读取对应的配套数据事件，渲染确认 UI。用户确认后调用 `POST /chat/approve`：

```json
{
  "approval_id": "uuid-xxx",
  "session_id": "abc-123",
  "decision": "approve"
}
```

拒绝时：`"decision": "reject"`, 可选 `"rejection_reason": "..."`。

---

### 15. `done` — 流结束

```
event: done
data: {}
```

或（有 HITL 暂停时）：

```
event: done
data: {"paused": true, "approval_id": "uuid-xxx"}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `paused` | bool | 是否因 HITL 暂停（可选） |
| `approval_id` | string | 暂停时的审批 ID（可选） |

前端用法：关闭 loading 态。若 `paused=true`，等待用户确认后调用 approve 接口。

---

### 16. `error` — 流异常

```
event: error
data: {"message": "Stream processing error..."}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `message` | string | 错误信息（截断到 200 字符） |

---

## 典型事件流时序

### 商品搜索场景

```
→ event: tool_call     data: {"tool": "product_search", "status": "calling"}
→ event: text          data: {"token": "I"}
→ event: text          data: {"token": " found"}
→ event: text          data: {"token": " some"}
... (持续 token 流)
→ event: message       data: {"agent": "SalesAgent", "text": "I found some great options..."}
→ event: product_cards data: {"cards": [...]}
→ event: variant_selector data: {"product_id": "...", "colors": [...], "sizes": [...], "variants": [...]}
→ event: done          data: {}
```

### 结账场景

```
→ event: tool_call          data: {"tool": "checkout", "status": "calling"}
→ event: message            data: {"agent": "SalesAgent", "text": "Ready to checkout!"}
→ event: checkout_card      data: {"discount_code": null, "checkout_url": "https://..."}
→ event: done               data: {}
```

### Agent 转接场景

```
→ event: handoff   data: {"from": "SalesAgent", "to": "ServiceAgent"}
→ event: text      data: {"token": "Hi"}
...
→ event: message   data: {"agent": "ServiceAgent", "text": "Hi, I'm the service agent..."}
→ event: done      data: {}
```
