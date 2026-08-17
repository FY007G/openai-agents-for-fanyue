# Add to Cart & Checkout — 前后端对接文档

> 核心设计：`add_to_cart` 和 `checkout` 是 **local tool**，AI 调用后只记录意图，由 SSE 层发射事件信号；前端负责执行 Shopify Cart API 并通过 `/chat/sync-cart` 回写状态。

---

## 1. 交互概览

```
用户: "我要买这个"
  │
  ├─ AI 调用 add_to_cart tool
  │   └─ SSE 发射: add_to_cart 事件（数组，item 内嵌 product_card）
  │
  ├─ 前端收到事件 → 遍历数组，渲染商品卡 + 加购 UI
  │   ├─ 有 variant_id → 直接调 Shopify Cart API → /chat/sync-cart
  │   └─ 无 variant_id → 渲染变体选择器 → 用户选择 → 调 Shopify Cart API → /chat/sync-cart
  │                    → 发送用户消息通知 AI（如 "我已经选好了 Red/S"）
  │
  ├─ AI 收到消息 → 引导结账
  │   └─ AI 调用 checkout tool
  │       └─ SSE 发射: checkout 事件
  │
  └─ 前端收到 checkout 事件 → 执行结算流程
      ├─ 有 discount_code → cartDiscountCodesUpdate
      ├─ cartQuery 获取最新 Cart + checkout URL
      └─ 展示确认 → 跳转 checkout URL
```

---

## 2. SSE 事件

### 2.1 `add_to_cart` — 加购意图 + 商品卡渲染数据

AI 调用 `add_to_cart` tool 后，SSE 发射单个 `add_to_cart` 事件。事件 data 是**数组**，每个元素包含加购 intent 和内嵌的 `product_card` 渲染数据。一个 agent turn 内的所有加购 intent 合并为一个事件，同时支持单件和批量场景。

**单件加购：**

```
event: add_to_cart
data: [
  {
    "product_id": "gid://shopify/Product/7894798729285",
    "selected_variant_id": "gid://shopify/ProductVariant/123" | null,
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
      ],
      "variant_colors": ["Red", "Blue"],
      "variant_sizes": ["S", "M", "L"]
    }
  }
]
```

**批量加购：**

```
event: add_to_cart
data: [
  {
    "product_id": "gid://shopify/Product/100",
    "selected_variant_id": null,
    "quantity": 1,
    "product_card": { ... }
  },
  {
    "product_id": "gid://shopify/Product/200",
    "selected_variant_id": "gid://shopify/ProductVariant/222",
    "quantity": 2,
    "product_card": { ... }
  }
]
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `product_id` | string | Shopify Product GID，**必填** |
| `selected_variant_id` | string \| null | 用户已选定变体时传入 GID；null 表示多变体需前端展示选择器 |
| `quantity` | int | 加购数量，默认 1 |
| `product_card` | object \| null | 商品卡渲染数据（查到时为完整 dict，查不到时为 null） |

**容错**：若 `product_card` 为 null（session 历史截断），前端已有 `product_id`，可主动 fallback 查询。

### 2.2 `product_cards` — 商品卡渲染数据（仅 SalesAgent 文本回复场景）

SalesAgent 在文本回复中提到商品时，SSE 会独立发射 `product_cards` 事件供前端渲染。此事件**不与 add_to_cart 关联**，格式不变。

```
event: product_cards
data: {
  "cards": [
    {
      "product_id": "gid://shopify/Product/7894798729285",
      "title": "Red Dress",
      ...
    }
  ]
}
```

### 2.3 `checkout` — 结算意图信号

AI 调用 `checkout` tool 后，SSE 发射此事件。

```
event: checkout
data: {
  "discount_code": "SUMMER20" | null
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `discount_code` | string \| null | AI 传入的折扣码（如有），前端据此应用折扣 |

注意：**不含 `cart_id`、`cart_items`**。前端自己管理 cart 状态，收到信号后调 `cartQuery` 获取最新数据，避免后端回传过时数据。

---

## 3. HTTP 接口

### 3.1 `POST /chat/sync-cart` — 回写购物车状态

前端执行完 Shopify Cart API 后调用此接口，将 cart 状态回写到 AI 服务的 session context。**不会恢复 agent run**，仅持久化状态。

**Request:**

```json
POST /chat/sync-cart
Content-Type: application/json

{
  "session_id": "abc-123",
  "shop_name": "my-store",
  "cart_id": "gid://shopify/Cart/xxx",
  "cart_items": [
    {
      "variant_id": "gid://shopify/ProductVariant/123",
      "title": "Small / Red",
      "quantity": 2,
      "price": "49.99"
    }
  ],
  "variant_id": "gid://shopify/ProductVariant/123"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `session_id` | string | 是 | 会话 ID |
| `shop_name` | string | 是 | 店铺名称 |
| `cart_id` | string | 是 | Shopify Storefront Cart ID |
| `cart_items` | CartItem[] | 否 | 购物车商品列表 |
| `variant_id` | string \| null | 否 | 单变体加购时的 variant ID |

**Response (200):**

```json
{"status": "ok"}
```

**Response (404):**

```json
{"error": "Session not found"}
```

---

## 4. 前端职责与流程

### 4.1 加购流程

```
1. 收到 add_to_cart 事件（数组格式）
2. 遍历数组，每个 item 的 product_card 提供渲染数据，叠加加购 UI

3a. selected_variant_id 非空（单变体）:
    → 直接调 Shopify cartCreate / cartLinesAdd
    → 调 POST /chat/sync-cart 同步状态
    → 完成（AI 已通过 tool return 回复"好的，我帮您加入购物车"）

3b. selected_variant_id 为 null（多变体）:
    → 从 product_card 的 variants 数据渲染变体选择器
    → 用户选择变体后调 Shopify cartCreate / cartLinesAdd
    → 调 POST /chat/sync-cart 同步状态
    → 发送用户消息到 AI，告知加购完成（如 "我已经选好了 Red / S"）
       ┗ 为什么：AI 此前回复了"请在商品卡选择变体"，正等待用户反馈；
          前端发送消息后 AI 才能感知 cart 状态更新，进而引导结账
```

### 4.2 结算流程

```
1. 收到 checkout 事件
2. 如有 discount_code → 调 Shopify cartDiscountCodesUpdate
3. 调 Shopify cartQuery 获取最新 Cart 状态（含折后价格 + checkout URL）
4. 展示结算确认对话框（价格明细）
5. 用户确认 → 跳转 checkout URL
```

### 4.3 需要调用的 Shopify Storefront API

| 步骤 | API | 说明 |
|------|-----|------|
| 首次加购 | `cartCreate` | 创建 Cart 并添加 line item |
| 再次加购 | `cartLinesAdd` | 向已有 Cart 添加 line item |
| 应用折扣 | `cartDiscountCodesUpdate` | 将 discount_code 应用到 Cart |
| 获取 Cart | `cartQuery` | 获取最新 Cart 状态 + checkout URL |

---

## 5. SSE 事件时序示例

### 单变体加购 → 结算

```
→ event: tool_call     data: {"tool": "add_to_cart", "status": "calling"}
→ event: tool_result   data: {"output": "Add-to-cart intent recorded..."}
→ event: add_to_cart   data: [{"product_id": "gid://.../Product/123", "selected_variant_id": "gid://.../ProductVariant/456", "quantity": 1, "product_card": {...}}]
→ event: message       data: {"agent": "SalesAgent", "text": "好的，我帮您把该商品加入购物车。"}
→ event: done          data: {}

   ─── 前端执行 Shopify Cart API + /chat/sync-cart ───

→ (用户发送: "结账")
→ event: tool_call     data: {"tool": "checkout", "status": "calling"}
→ event: tool_result   data: {"output": "Checkout intent recorded..."}
→ event: checkout      data: {"discount_code": null}
→ event: message       data: {"agent": "SalesAgent", "text": "好的，正在为您准备结算。"}
→ event: done          data: {}

   ─── 前端执行结算流程 ───
```

### 多变体加购（需用户选变体）

```
→ event: tool_call     data: {"tool": "add_to_cart", "status": "calling"}
→ event: tool_result   data: {"output": "Add-to-cart intent recorded (multiple variants)..."}
→ event: add_to_cart   data: [{"product_id": "gid://.../Product/789", "selected_variant_id": null, "quantity": 1, "product_card": {...}}]
→ event: message       data: {"agent": "SalesAgent", "text": "好的，请在商品卡选择想要的变体并确认。"}
→ event: done          data: {}

   ─── 前端渲染变体选择器 → 用户选择 → Shopify Cart API + /chat/sync-cart → 发送用户消息 ───

→ (AI 收到: "我已经选好了 Red / S")
→ event: text        data: {"token": "好的"...}
→ event: message     data: {"agent": "SalesAgent", "text": "好的，已为您加入购物车。需要我帮您结账吗？"}
→ event: done        data: {}
```

### 批量加购（一次加多件）

```
→ event: add_to_cart   data: [{"product_id": "gid://.../Product/1", "product_card": {...}, ...}, {"product_id": "gid://.../Product/2", "product_card": {...}, ...}]
→ event: message       data: {"agent": "SalesAgent", "text": "好的，两件商品都已加入购物车。"}
→ event: done          data: {}
```

---

## 6. 常见问题

**Q: 前端加购完成后，需要发用户消息通知 AI 吗？**
- 单变体（selected_variant_id 非空）：不需要。AI 已通过 tool return 回复"好的，我帮您加入购物车"，用户下次消息（如"结账"）时 AI 自然读到最新 cart。
- 多变体（selected_variant_id 为 null）：**需要**。AI 回复了"请在商品卡选择变体"，正等待用户反馈；前端完成加购后应发送一条用户消息（如"我已经选好了 Red/S"），AI 收到后才能感知 cart 更新并引导结账。


**Q: discount_code 从哪来？**
用户在对话中提到优惠码时，AI 会传入 `discount_code`。前端收到 `checkout` 事件后，用 `cartDiscountCodesUpdate` 应用到 Cart。
