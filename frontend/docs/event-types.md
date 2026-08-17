# 用户行为事件类型

前端 Pixel 采集的所有事件类型，供 UI 展示与 AI Agent 对接参考。

## 通用字段

每个事件上报时均附带以下基础字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `shop` | string | 商店 myshopifyDomain |
| `visitorId` | string | 访客唯一标识（cookie `_bt_visitor_id`） |
| `occurredAt` | number | 事件发生时间戳（ms） |
| `pageUrl` | string | 当前页面 URL |
| `referrer` | string | 来源页面 |
| `userAgent` | string | 浏览器 UA |

## 事件列表

### 1. page_view — 进入店铺

| 字段 | 类型 | 说明 |
|---|---|---|
| — | — | 仅通用字段 |

> 来源：`analytics.subscribe("page_viewed")`

---

### 2. product_view — 查看商品

| 字段 | 类型 | 说明 |
|---|---|---|
| `productId` | string | 商品 ID |
| `productTitle` | string | 商品标题 |
| `variantId` | string | SKU ID |
| `value` | number | 商品价格 |
| `currency` | string | 货币代码（如 USD / CNY） |

> 来源：`analytics.subscribe("product_viewed")`

---

### 3. add_to_cart — 加入购物车

| 字段 | 类型 | 说明 |
|---|---|---|
| `productId` | string | 商品 ID |
| `productTitle` | string | 商品标题 |
| `variantId` | string | SKU ID |
| `value` | number | 行项总价 |
| `currency` | string | 货币代码 |

> 来源：`analytics.subscribe("product_added_to_cart")`

---

### 4. remove_from_cart — 移出购物车

| 字段 | 类型 | 说明 |
|---|---|---|
| `productId` | string | 商品 ID |
| `productTitle` | string | 商品标题 |
| `variantId` | string | SKU ID |

> 来源：`analytics.subscribe("product_removed_from_cart")`

---

### 5. checkout_start — 发起结账

| 字段 | 类型 | 说明 |
|---|---|---|
| `value` | number | 结账总额 |
| `currency` | string | 货币代码 |
| `metadata.itemCount` | number | 购物车行项数 |

> 来源：`analytics.subscribe("checkout_started")`

---

### 6. purchase — 完成支付

| 字段 | 类型 | 说明 |
|---|---|---|
| `orderId` | string | 订单 ID |
| `value` | number | 订单总额 |
| `currency` | string | 货币代码 |

> 来源：`analytics.subscribe("checkout_completed")`

---

### 7. search — 搜索商品

| 字段 | 类型 | 说明 |
|---|---|---|
| `query` | string | 搜索关键词 |

> 来源：`analytics.subscribe("search_submitted")`

---

### 8. view_category — 浏览分类

| 字段 | 类型 | 说明 |
|---|---|---|
| `categoryName` | string | 分类/集合名称 |

> 来源：`analytics.subscribe("collection_viewed")`

---

### 9. variant_select — 切换商品变体

| 字段 | 类型 | 说明 |
|---|---|---|
| `variantId` | string | 选中的 SKU ID |

> 来源：DOM `change` 事件，监听 `name="id"` 的表单元素（自定义采集）

---

### 10. pdp_dwell_15s — 商品页停留 15 秒

| 字段 | 类型 | 说明 |
|---|---|---|
| `productId` | string | 商品 ID |
| `variantId` | string | SKU ID |
| `metadata.dwellSeconds` | number | 固定值 15 |

> 来源：`product_viewed` 后 setTimeout 15s 触发（自定义采集）

---

### 11. pdp_dwell_30s — 商品页停留 30 秒

| 字段 | 类型 | 说明 |
|---|---|---|
| `productId` | string | 商品 ID |
| `variantId` | string | SKU ID |
| `metadata.dwellSeconds` | number | 固定值 30 |

> 来源：`product_viewed` 后 setTimeout 30s 触发（自定义采集）

---

## 事件分类

### 按采集方式

- **Shopify 标准事件**（9 个）：page_view, product_view, add_to_cart, remove_from_cart, checkout_start, purchase, search, view_category, 以及 pdp_dwell 触发源 product_viewed
- **自定义采集**（2 个）：variant_select（DOM 监听）、pdp_dwell_15s / pdp_dwell_30s（延时触发）

### 按漏斗阶段

| 阶段 | 事件 |
|---|---|
| 浏览 | page_view, view_category, search |
| 商品关注 | product_view, variant_select, pdp_dwell_15s, pdp_dwell_30s |
| 加购 | add_to_cart, remove_from_cart |
| 结账 | checkout_start, purchase |
