# AI Sales Agent — 产品功能说明文档

> 面向前端与设计团队 | 2026-06

---

## 1. 产品概述

**AI Sales Agent** 是 Shopify 独立站的 AI 运营中枢。它由一个 AI 店长和多个 AI 员工组成，实时监控店铺消费者行为，自主判断并执行销售触达——无需商家手动配置规则。

### 1.1 三大子系统

| 子系统 | 代码仓库 | 核心职责 |
|--------|----------|----------|
| **AI Chatbot** | `openai_agents` | 对话式 AI 销售与客服，通过 Chatbot 聊天窗口与消费者交互 |
| **消费者行为追踪器** | `customer-behavior-tracker` | 前端行为埋点采集、Admin 数据看板、弹窗卡片渲染 |
| **后端调度服务** | `true_sales_agent` | AI 决策引擎、Action 调度中枢、AI 店长对话 |

### 1.2 系统协作关系

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Shopify 店铺前端                             │
│                                                                     │
│  ┌─────────────────┐  ┌──────────────────┐  ┌───────────────────┐  │
│  │ 行为埋点 JS      │  │ Chatbot 聊天窗口  │  │ 弹窗卡片容器      │  │
│  │ (behavior-       │  │ (SSE 事件流)      │  │ (WebSocket 推送)  │  │
│  │  tracker.js)     │  │                  │  │                   │  │
│  └────────┬────────┘  └────────┬─────────┘  └────────┬──────────┘  │
└───────────┼─────────────────────┼──────────────────────┼────────────┘
            │ POST /api/events     │ POST /chat           │ WebSocket
            │ Webhooks             │ SSE response          │
            ▼                      ▼                       ▼
┌───────────────────────┐  ┌──────────────────────────────────────┐
│ 消费者行为追踪器       │  │         后端调度服务                   │
│ (customer-behavior-   │  │  (true_sales_agent)                  │
│  tracker)             │  │                                      │
│                       │  │  ┌──────────────┐  ┌──────────────┐  │
│ - 事件采集与存储       │──│─▶│ SalesAgent   │  │ Action       │  │
│ - Admin 数据看板       │  │  │ (LLM 决策)   │  │ Dispatcher   │  │
│ - 仪表盘数据 API      │  │  └──────────────┘  │ (安全网关)    │  │
│                       │  │                    └──────────────┘  │
└───────────────────────┘  │  ┌──────────────┐                    │
                            │  │ StoreManager │ ◀── 商家对话窗口    │
                            │  │ (AI 店长)     │                    │
                            │  └──────────────┘                    │
                            └──────────────────────────────────────┘
                                        │
                                        ▼
                            ┌──────────────────────────────┐
                            │     AI Chatbot (openai_agents)│
                            │  SalesAgent / ServiceAgent    │
                            │  EventAnalysisAgent           │
                            └──────────────────────────────┘
```

### 1.3 核心数据闭环

```
用户行为 → AI 观察到 → AI 判断 → AI 选择最优触达方式 → 自动执行 → 收到行为反馈 → 更新判断
```

---

## 2. AI Chatbot 功能（openai_agents）

### 2.1 Agent 架构

系统采用 **2-Agent + 1-Router** 架构，外加 1 个事件分析 Agent：

| Agent | 角色 | 触发方式 |
|-------|------|----------|
| **IntentRouter** | 意图分类器，将用户消息路由到正确 Agent | 每轮对话的首条消息（仅首轮） |
| **SalesAgent** | 销售智能体，处理完整购物生命周期 | 用户购物意图 |
| **ServiceAgent** | 客服智能体，处理售后与政策查询 | 用户售后意图 |
| **EventAnalysisAgent** | 事件分析智能体，分析行为流并主动触达 | 后端推送事件流 |

```
                    用户消息
                        │
                        ▼
               ┌──────────────────┐
               │  Intent Router   │  ◄── Regex 匹配，service 优先
               └────────┬─────────┘
                        │
            ┌───────────┴───────────┐
            ▼                       ▼
   ┌──────────────┐         ┌──────────────┐
   │  SalesAgent  │◄───────▶│ ServiceAgent │
   │              │ Handoff │              │
   │ Greeting     │ +       │ 订单查询     │
   │ Need Discovery│ as_tool│ 物流查询     │
   │ Product Search│        │ 退换货       │
   │ Recommend    │         │ 政策/FAQ     │
   │ Cart/Checkout│         │              │
   └──────────────┘         └──────────────┘
```

### 2.2 SalesAgent — 销售智能体

**对话阶段（Stage）：**

| 阶段 | 名称 | 说明 |
|------|------|------|
| 1 | GREETING | 用户打招呼或闲聊，Agent 自然回应并在 1-2 轮内引导向购物 |
| 2 | NEED_DISCOVERY | 用户有模糊购物需求，Agent 收集约束（预算、用途、风格、颜色、尺码） |
| 3 | SEARCH | 转化需求为搜索条件，调用商品搜索 |
| 4 | RECOMMEND | 搜索结果可用，排序/过滤/解释推荐理由，查询折扣 |
| 5 | COMPARE | 用户对比多个商品，Agent 生成对比表格 |
| 6 | PURCHASE | 用户准备购买，执行加购 → 结账流程 |

**工具清单（9 + 1 个 Agent-as-Tool）：**

| 工具名 | 作用 | 前端需要的 UI |
|--------|------|---------------|
| `product_search` | 搜索店铺商品，支持关键词/颜色/尺码/价格/排序 | 产品卡片列表 |
| `best_seller` | 获取热销商品（近 30 天 GMV 排行） | 产品卡片列表 |
| `add_to_cart` | 将商品加入购物车 | 购物车确认卡片 |
| `checkout` | 生成结账链接 | 结账卡片 |
| `discount_query` | 查询可用折扣和促销 | 折扣卡片 |
| `bundle_query` | 查询捆绑套餐和组合优惠 | 捆绑优惠卡片 |
| `update_user_profile` | 更新用户画像 | 无（静默执行） |
| `transfer_to_human` | 请求转人工客服 | 转人工提示 |
| `get_customer_outreach_history` | 查询已发送的主动触达记录 | 无（Agent 内部使用） |
| `query_service_info` | Agent-as-Tool：辅助查询售后信息 | 消息气泡（不离开购物流程） |

### 2.3 ServiceAgent — 客服智能体

**服务场景：**

| 场景 | 核心工具 | 说明 |
|------|----------|------|
| 订单查询 | `order_query` | 需订单号 + 邮箱验证 |
| 物流追踪 | `shipping_query` | 支持订单查询和追踪号直接查询（17track API） |
| 退换货查询 | `return_query` | 查询退货/退款状态 |
| 退换货操作 | `return_tool` | 发起退货，**需 HITL 审批** |
| 政策查询 | `policy_query` | 查询退货/物流/隐私/服务条款 |
| 知识库搜索 | `knowledge_search` | ES hybrid RAG 检索 |
| 知识库文件列表 | `list_knowledge_files` | 列出可用文档 |
| 知识库文档阅读 | `read_knowledge_document` | 读取完整文档内容 |
| 转人工 | `transfer_to_human` | 请求人工客服 |

### 2.4 Agent 间协作模式

**两种模式，根据场景自动选择：**

| 模式 | 何时使用 | 例子 |
|------|----------|------|
| **Handoff（意图切换）** | 用户主要关注点转移 | "不买了，查下订单到哪了" → SalesAgent → ServiceAgent |
| **Agent-as-Tool（辅助查询）** | 用户需要跨领域信息但不离开当前流程 | 购物中问"这个能退货吗" → SalesAgent 调用 ServiceAgent 获取答案，继续购物 |

**关键体验：** Handoff 时 SalesAgent 保存当前购物状态，回切时恢复——用户感觉不到断点。

### 2.5 EventAnalysisAgent — 事件分析智能体

**职责：** 接收消费者行为事件流，分析行为模式，自主决策是否主动触达。

**决策流程：**

1. **分析事件流** — 理解行为序列（不是孤立事件）
2. **评估是否需要触达** — 意图强度是否足够
3. **选择最优动作** — 一次分析最多 1 个动作
4. **生成个性化内容** — 参考用户画像和历史动作
5. **风险分级** — 低风险自动执行，高风险需商家审批
6. **创建动作** — Email 或站内消息

**行为模式识别：**

| 行为模式 | 解读 | 建议动作 |
|----------|------|----------|
| 同商品反复浏览 ×3+ | 犹豫期 | 站内消息推送折扣/库存提醒 |
| 加购 → 进入结算 → 弃购 | 高意图弃购 | Email 弃购挽回（含折扣） |
| 不同商品同类目浏览 | 比价阶段 | 站内消息推荐热销款 |
| 浏览 5 分钟无加购后离开 | 流失风险 | Email 引导回访 |
| 下单完成 | 成交 | Email 交叉销售 |
| 搜索无结果 | 需求未满足 | 站内消息推荐替代品 |

**工具清单：**

| 工具 | 作用 |
|------|------|
| `get_customer_interactions` | 读取用户近期 Chatbot 交互上下文 |
| `get_user_profile` | 读取用户画像 |
| `get_action_history` | 读取近 7 天已执行动作（7 天去重） |
| `create_email_action` | 创建 Email 动作 |
| `create_site_message_action` | 创建站内消息动作 |
| `get_product_info` | 查询商品详情（生成个性化内容） |

### 2.6 HITL（Human-in-the-Loop）审批机制

部分敏感操作需要用户确认后才执行：

| 工具 | 是否需要审批 | 说明 |
|------|-------------|------|
| `return_tool` | **是** | 发起退货前需用户确认 |
| `add_to_cart` | **是** | 加购前需用户确认（前端执行实际 Shopify API） |
| `checkout` | **是** | 结账前需用户确认购物车内容 |

**审批流程：**

```
Agent 调用需审批工具 → 流暂停 → SSE 推送数据事件 + approval_required 信号
                                          │
                                          ▼
                              前端渲染确认 UI
                                          │
                          ┌───────────────┴───────────────┐
                          ▼                               ▼
                     用户确认                           用户拒绝
                          │                               │
               POST /chat/approve              POST /chat/approve
               decision=approve                decision=reject
                          │                               │
                          ▼                               ▼
                   流继续执行                         Agent 收到拒绝原因
```

---

## 3. Chatbot UI 组件规范

Chatbot 聊天窗口是消费者与 AI 交互的唯一界面。所有功能通过 SSE 事件流驱动前端渲染。

### 3.1 SSE 事件类型总览

| # | event | 用途 | 前端渲染 |
|---|-------|------|----------|
| 1 | `text` | LLM 逐 token 输出 | 追加 token 到消息气泡（打字机效果） |
| 2 | `message` | Agent 完成一条完整回复 | 最终替换/确认消息气泡内容 |
| 3 | `tool_call` | 开始调用工具 | 展示 loading 态："正在搜索商品..." |
| 4 | `tool_result` | 工具返回结果 | 通常不渲染，数据由专属 card 事件提供 |
| 5 | `product_cards` | Agent 提及了产品 | 渲染产品卡片列表 |
| 6 | `discount_card` | 查询到优惠信息 | 渲染折扣/促销卡片 |
| 7 | `review_card` | 查询到商品评价 | 渲染评价卡片 |
| 8 | `bundle_card` | 查询到捆绑优惠 | 渲染套餐卡片 |
| 9 | `variant_selector` | 产品有多个规格 | 渲染颜色/尺码选择器 |
| 10 | `checkout_card` | 用户确认结账 | 渲染「去结账」按钮 |
| 11 | `handoff` | Agent 间转接 | 显示转接提示 |
| 12 | `human_handoff` | 请求人工客服 | 显示转人工提示 |
| 13 | `checkout_summary` | checkout 暂停，展示购物车 | 渲染购物车确认卡片 |
| 14 | `approval_required` | 需用户确认的操作 | 纯信号，配合对应数据事件渲染确认 UI |
| 15 | `done` | 流结束 | 关闭 loading；若 paused=true 则等待审批 |
| 16 | `error` | 流异常 | 显示错误提示 |

### 3.2 产品卡片 (product_cards)

**触发时机：** SalesAgent 在回复中提及具体产品时。

**数据格式：**

```json
{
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
  ],
  "selected_variant_id": "gid://shopify/ProductVariant/123",
  "quantity": 1
}
```

**UI 规范：**
- 卡片式布局，每个产品一张卡片
- 展示：商品图片、名称、价格、品牌、库存状态
- 若有 `variant_colors` 或 `variant_sizes`，同时触发 `variant_selector` 事件
- `selected_variant_id` 非空时，高亮已选变体，并显示加购按钮

### 3.3 变体选择器 (variant_selector)

**触发时机：** 产品有多个规格（颜色/尺码）时，与 product_cards 配合。

**数据格式：**

```json
{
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

**UI 规范：**
- 色块选择器：点击色块高亮，过滤可选尺码
- 尺码选择器：点击尺码高亮，显示对应价格和库存
- 缺货变体灰显 + "Out of Stock" 标记
- 用户选择后，发送消息时携带 `variant_id`

### 3.4 折扣卡片 (discount_card)

**数据格式：**

```json
{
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

**UI 规范：**
- 突出显示折扣力度（如 "20% OFF"）
- 展示优惠码（可一键复制）
- 显示过期时间

### 3.5 评价卡片 (review_card)

**数据格式：**

```json
{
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

**UI 规范：**
- 星级评分 + 评论者 + 日期
- 评论标题加粗，正文截断展示

### 3.6 捆绑优惠卡片 (bundle_card)

**数据格式：**

```json
{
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

**UI 规范：**
- 套餐名称 + 折扣力度
- 涉及商品缩略图
- 优惠码 + 过期时间

### 3.7 结账卡片 (checkout_card)

**触发时机：** checkout 工具执行成功后。

**数据格式：**

```json
{
  "discount_code": "SUMMER20",
  "checkout_url": "https://shop.myshopify.com/cart/..."
}
```

**UI 规范：**
- 如果有 discount_code，显示已应用的优惠码
- 「去结账」按钮，点击跳转 `checkout_url`（Shopify 结账页）

### 3.8 购物车确认卡片 (checkout_summary)

**触发时机：** checkout 需 HITL 审批时，先发射此事件提供购物车数据。

**数据格式：**

```json
{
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

**UI 规范：**
- 购物车商品列表：商品名、规格、数量、单价
- 可删除商品、修改数量
- 底部「确认结账」按钮
- 用户确认后，前端调用 Shopify Cart API 执行 checkout，再调 `POST /chat/approve`

### 3.9 Agent 转接提示 (handoff)

**数据格式：**

```json
{
  "from": "SalesAgent",
  "to": "ServiceAgent"
}
```

**UI 规范：** 显示提示如 "正在为您转接售后客服..."

### 3.10 转人工提示 (human_handoff)

**数据格式：**

```json
{
  "session_id": "abc-123",
  "customer_id": "cust_456",
  "shop_name": "my-store",
  "reason": "complex return dispute",
  "urgency": "normal",
  "summary": "Customer wants to return a damaged item...",
  "requested_at": 1717948800.0
}
```

**UI 规范：** "正在为您转接人工客服，请稍候..."

### 3.11 HITL 审批信号 (approval_required)

**触发时机：** 需用户确认的操作（add_to_cart / checkout / return_tool）。

**数据格式：**

```json
{
  "approval_id": "uuid-xxx",
  "tool": "add_to_cart"
}
```

**UI 规范：**
- 收到此事件后，根据 `tool` 字段读取对应数据事件渲染确认 UI
- 用户确认后调用 `POST /chat/approve`：

```json
{
  "approval_id": "uuid-xxx",
  "session_id": "abc-123",
  "decision": "approve"
}
```

- 拒绝时：`"decision": "reject"`，可选 `"rejection_reason": "..."`

### 3.12 流结束 (done)

```json
// 正常结束
{"event": "done", "data": {}}

// HITL 暂停
{"event": "done", "data": {"paused": true, "approval_id": "uuid-xxx"}}
```

**UI 规范：** 关闭 loading 态。若 `paused=true`，等待用户审批确认。

---

## 4. Chatbot API 端点

| 端点 | 方法 | 用途 |
|------|------|------|
| `/chat` | POST | 发送消息，接收 SSE 流式响应 |
| `/chat/{session_id}/history` | GET | 获取对话历史 |
| `/chat/approve` | POST | HITL 审批（确认/拒绝） |
| `/chat/sync-cart` | POST | 前端同步购物车状态 |
| `/webhook/shopify` | POST | Shopify Webhook（订单创建等） |
| `/admin/knowledge/upload` | POST | 上传知识库文档 |
| `/events/analyze` | POST | 事件流分析（EventAnalysisAgent） |
| `/events/actions/pending` | GET | 查询待审批动作 |
| `/events/actions/{action_id}/approve` | POST | 审批通过主动触达动作 |
| `/events/actions/{action_id}/reject` | POST | 拒绝主动触达动作 |
| `/events/actions/history` | GET | 查询动作历史 |
| `/health` | GET | 健康检查 |

### 4.1 POST /chat

**请求：**

```json
{
  "message": "I want a red dress",
  "session_id": "abc-123",
  "shop_name": "my-store",
  "customer_id": "cust_456",
  "customer_email": "user@example.com",
  "language": "en"
}
```

**响应：** SSE 事件流（见第 3 章）

### 4.2 POST /chat/approve

**请求：**

```json
{
  "approval_id": "uuid-xxx",
  "session_id": "abc-123",
  "shop_name": "my-store",
  "decision": "approve",
  "rejection_reason": null,
  "tool_output": null
}
```

**响应：** SSE 事件流（审批后 Agent 继续执行）

### 4.3 POST /events/analyze

**请求（事件流）：**

```json
{
  "shop_name": "my-store",
  "customer_id": "cust_456",
  "customer_email": "user@example.com",
  "stream_trigger": "checkout_abandoned",
  "events": [
    {
      "event_id": "evt_001",
      "event_type": "add_to_cart",
      "shop_name": "my-store",
      "customer_id": "cust_456",
      "customer_email": "user@example.com",
      "session_id": "sess_789",
      "timestamp": "2026-06-15T10:00:00Z",
      "payload": {"product_id": "gid://shopify/Product/123", "price": 49.99}
    },
    {
      "event_id": "evt_002",
      "event_type": "checkout_abandoned",
      "timestamp": "2026-06-15T10:15:00Z",
      "payload": {"cart_id": "cart_xxx", "total": 49.99}
    }
  ]
}
```

**响应：**

```json
{
  "shop_name": "my-store",
  "customer_id": "cust_456",
  "analysis_summary": "用户加购后进入结算但弃购，意图强度高",
  "action": {
    "action_id": "act_xxx",
    "action_type": "email",
    "action_content": {
      "to": "user@example.com",
      "subject": "Your cart is waiting!",
      "body": "Hi! You left items in your cart..."
    },
    "risk_level": "low",
    "status": "approved",
    "trigger_events": ["evt_001", "evt_002"]
  },
  "skipped_reason": null
}
```

---

## 5. 消费者行为追踪器功能（customer-behavior-tracker）

### 5.1 前端埋点事件

通过 Shopify Web Pixel (behavior-tracker.js) 在消费者浏览器端采集：

| 事件类型 | 采集方式 | Payload 关键字段 |
|----------|----------|-----------------|
| `page_view` | 前端 JS | url, referrer, duration |
| `product_view` | 前端 JS | product_id, variant_id, price |
| `add_to_cart` | 前端 JS + Webhook | product_id, variant_id, quantity, price |
| `remove_from_cart` | 前端 JS | removed_product_id |
| `search` | 前端 JS | query, filters, result_count |
| `checkout_start` | Webhook | checkout_id, cart_total |
| `purchase` | Webhook | order_id, total_amount |
| `wishlist_add` | 前端 JS | product_id |

**事件上报 API：**

```
POST /api/events
Body: {
  "shop": "my-shop.myshopify.com",
  "visitorId": "v_xxx",
  "eventType": "product_view",
  "productId": "12345",
  "productTitle": "Product Name"
}
```

### 5.2 Admin 仪表盘

位于 Shopify Admin 后台，使用 Shopify Polaris 组件库。

**功能模块：**

| 模块 | 说明 |
|------|------|
| **数据概览** | 总事件数、访客数、总收入、订单数 |
| **事件分布统计** | 按事件类型的分布柱状图 |
| **转化漏斗分析** | 页面浏览 → 商品浏览 → 加购 → 结账 → 购买，各环节转化率 |
| **热门商品排行** | 被浏览/加购最多的商品 |
| **最近事件列表** | 实时滚动的事件流 |
| **实时更新** | 通过 WebSocket 推送，仪表盘自动刷新 |

**技术栈：** React Router + Shopify App SDK + Prisma ORM + SQLite + TailwindCSS + Polaris

### 5.3 Shopify Webhooks

| Webhook | 事件 | 用途 |
|---------|------|------|
| `app/uninstalled` | 应用卸载 | 清理数据 |
| `orders/create` | 订单创建 | 记录购买事件、更新用户画像 |
| `carts/create` | 购物车创建 | 记录加购事件 |
| `carts/update` | 购物车更新 | 追踪购物车变化 |
| `checkouts/create` | 结账开始 | 记录结账事件 |

### 5.4 7 种弹窗卡片 UI 规范

这些卡片由后端调度服务的 SalesAgent 决策生成，通过 WebSocket 推送到前端渲染。

#### 5.4.1 优惠券卡片 (coupon_card)

**参数结构：**

```json
{
  "action_type": "coupon_card",
  "reason": "专属限时优惠，感谢您的浏览！",
  "card_type": "direct",
  "discount_code": "SAVE10NOW"
}
```

**card_type 交互样式：**

| 类型 | 交互方式 |
|------|----------|
| `direct` | 直接展示优惠码，可一键复制 |
| `spin` | 转盘抽奖，用户点击旋转 |
| `grid9` | 九宫格翻牌，用户点击翻牌 |
| `scratch` | 刮刮卡，用户滑动刮开 |

**UI 规范：**
- 弹窗居中或右下角弹出
- 突出折扣力度
- 优惠码可复制
- 「立即使用」按钮

#### 5.4.2 商品推荐卡片 (product_recommendation)

**参数结构：**

```json
{
  "action_type": "product_recommendation",
  "reason": "根据您的浏览记录，为您推荐这几款热销商品",
  "product_ids": ["gid://shopify/Product/1234567890", "gid://shopify/Product/9876543210"]
}
```

**UI 规范：**
- 横向滚动卡片列表，每张展示商品缩略图、名称、价格
- 「加入购物车」快捷按钮
- 「查看详情」链接到商品页

#### 5.4.3 智能助手消息 (smart_assistant_text)

**参数结构：**

```json
{
  "action_type": "smart_assistant_text",
  "reason": "主动破冰，消除购买顾虑",
  "content": "👋 您好！看您在这里浏览了一会儿，需要帮您了解商品详情或优惠活动吗？",
  "quick_replies": ["查看优惠", "了解退换货", "推荐商品"]
}
```

**UI 规范：**
- 右下角 Chatbot 图标弹出气泡消息
- 正文不超过 2 句话
- 底部快捷回复按钮（最多 5 个）
- 点击快捷回复 → 打开 Chatbot 对话窗口并发送对应消息


#### 5.4.7 用户反馈卡(待定)




**UI 规范：**
- 购物车总金额
- 库存紧迫感文案
- 「立即付款」按钮

### 5.5 弹窗卡片通用交互规范

| 规则 | 说明 |
|------|------|
| **防骚扰** | 同一用户 30 分钟内最多触发 1 次弹窗 |
| **静默模式** | 用户连续关闭 2 次弹窗后，30 分钟内不再弹出 |
| **关闭/忽略** | 每张卡片右上角有关闭按钮，点击关闭视为 dismiss |
| **位置** | 右下角（与 Chatbot 图标相邻） |
| **动画** | 滑入/滑出，时长 300ms |
| **最大展示** | 同一屏幕最多展示 1 张卡片 |

---

## 6. 后端调度服务功能（true_sales_agent）

### 6.1 架构总览

```
┌───────────────────┐
│  事件时间线        │ ◀── 前端埋点 → 后端规范化 → Redis Session Timeline
│  (Redis)           │
└────────┬──────────┘
         │ 触发分析
         ▼
┌───────────────────┐
│  SalesAgent       │ ◀── LLM 决策：是否需要干预？什么动作？什么内容？
│  (LLM 决策引擎)    │     输入：时间线 + 用户画像 + 可用优惠
│                   │     输出：Action 对象
└────────┬──────────┘
         │ Action 入队
         ▼
┌───────────────────┐
│  Action Dispatcher│ ◀── 安全网关：三重验证
│  (调度中枢)        │     验证通过 → 执行（前端卡片/Email/SMS）
│                   │     验证失败 → 拒绝 + 教训反馈
└────────┬──────────┘
         │ 执行结果
         ▼
┌───────────────────┐
│  StoreManager     │ ◀── AI 店长：与商家对话
│  (AI 店长)         │     工具：销售数据、访客数、库存、动作历史、漏斗
└───────────────────┘
```

### 6.2 SalesAgent（LLM 决策引擎）

**输入：**

| 数据 | 来源 | 说明 |
|------|------|------|
| 事件时间线 | Redis Session Timeline | 最近 20 条用户行为事件 |
| 用户画像 | User Profile Service | 偏好、购买历史 |
| 可用优惠 | Shopify Discount API | 当前可用的折扣码 |

**输出：** 一个 Action 对象（或 None 表示不干预）

**决策逻辑：**
1. 检查静默模式（2 次关闭弹窗 → 30 分钟静默）
2. 识别当前页面和用户状态
3. 组装 Prompt → LLM 推理
4. 解析 LLM 输出为 Action
5. 入队等待 Dispatcher 处理

### 6.3 9 种 Action 模板

| # | action_type | 触达渠道 | 说明 |
|---|-------------|----------|------|
| 1 | `coupon_card` | 前端弹窗 | 优惠券卡片 |
| 2 | `product_recommendation` | 前端弹窗 | 商品推荐卡片 |
| 3 | `smart_assistant_text` | 前端弹窗 | 智能助手消息 |
| 4 | `countdown_timer` | 前端弹窗 | 倒计时卡片 |
| 5 | `feedback_reward` | 前端弹窗 | 反馈奖励卡片 |
| 6 | `free_shipping` | 前端弹窗 | 免运费提醒 |
| 7 | `cart_payment_reminder` | 前端弹窗 | 购物车付款提醒 |
| 8 | `email` | 邮件 | 异步触达（用户离线时） |
| 9 | `sms` | 短信 | 异步触达（用户离线时） |

**Action 执行路由：**

| 类型 | 执行方式 |
|------|----------|
| 前端弹窗类 (1-7) | Redis Publish → WebSocket → 前端渲染卡片 |
| Email (8) | 调用邮件服务 (Klaviyo/SMTP) |
| SMS (9) | 调用短信服务 (Postscript) |

### 6.4 Action Dispatcher（安全网关）

**三重验证：**

| 验证器 | 检查内容 | 拒绝原因 |
|--------|----------|----------|
| **StatusValidator** | 用户状态是否已改变（已购买/已离开） | `state_changed` |
| **RiskControlValidator** | 30 分钟防骚扰窗口，用户是否连续关闭 2 次 | `risk_cooldown` |
| **ProfitInventoryValidator** | 折扣是否侵蚀利润，商品是否有库存 | `profit_insufficient` / `inventory_out` |

**Action 生命周期：**

```
PENDING → VALIDATING → [EXECUTED | REJECTED]
                        │            │
                        │            └─ rejection_reason + lesson_learned
                        └─ 记录 AI_INTERVENTION 事件到时间线
```

### 6.5 StoreManager（AI 店长）

**角色：** 与商家对话的 AI 店长，称呼商家为 "Boss"。

**6 个工具：**

| 工具 | 用途 |
|------|------|
| `query_daily_sales` | 查询当日 GMV、订单数、客单价 |
| `get_intercepted_orders_count` | AI 拦截/追回的弃购订单数及挽回金额 |
| `get_active_visitors` | 当前在线访客数和高意向访客数 |
| `check_current_inventory` | 查询商品库存量 |
| `get_action_history` | 最近的 AI 动作执行历史（类型、状态、用户反馈） |
| `get_funnel_analysis` | 页面转化漏斗数据 |

**交互方式：** ReAct 模式（Thought → Action → Observation → Final Answer），最多 5 轮迭代。

### 6.6 后端追踪的事件类型

| 区域 | 事件 | 说明 |
|------|------|------|
| 首页 | `Visitor Enter Store` | 进入店铺 |
| | `Scrolling Homepage` | 滚动浏览 |
| | `Search Product` | 搜索商品 |
| 分类页 | `View Category` | 浏览分类 |
| | `Filter/Sort Applied` | 筛选/排序 |
| | `Load More/Next Page` | 加载更多 |
| 商品详情页 | `View Product` | 查看商品 |
| | `PDP Dwell Time 15s/30s` | 停留超过 15/30 秒 |
| | `Selecting Variant` | 选择规格 |
| 购物车/结账 | `Add to Cart` | 加入购物车 |
| | `View Cart` | 查看购物车 |
| | `Remove from Cart` | 从购物车移除 |
| | `Initiate Checkout` | 开始结账 |
| | `Payment Completed` | 完成支付 |
| 其他页面 | `View About Us / Story` | 查看品牌故事 |
| | `Check Shipping Policy` | 查看物流政策 |
| | `Track Order` | 查询订单 |
| 全局/退出 | `Exit Store` | 离开店铺 |
| | `Click Chatbot Icon` | 点击 Chatbot 图标 |

---

## 7. 接口对接总览

### 7.1 Chatbot 对话流

```
前端                          后端 (openai_agents)
 │                                │
 │─── POST /chat ────────────────▶│
 │    {message, session_id,       │  1. IntentRouter 分类（仅首轮）
 │     shop_name, ...}            │  2. 加载/创建 AgentContext
 │                                │  3. Runner.run_streamed()
 │◀── SSE: text ─────────────────│  4. 逐 token 流式输出
 │◀── SSE: tool_call ────────────│  5. 工具调用状态
 │◀── SSE: message ──────────────│  6. 完整回复
 │◀── SSE: product_cards ────────│  7. 产品卡片数据
 │◀── SSE: variant_selector ─────│  8. 变体选择器
 │◀── SSE: approval_required ────│  9. HITL 审批信号（如有）
 │◀── SSE: done ─────────────────│  10. 流结束
 │                                │
 │─── POST /chat/approve ────────▶│  11. 用户审批（如有 HITL）
 │◀── SSE: (继续执行) ────────────│  12. 审批后继续
```

### 7.2 行为追踪 → 主动触达流

```
前端                          后端调度 (true_sales_agent)
 │                                │
 │─── POST /api/events ──────────▶│  1. 行为事件采集
 │                                │  2. 写入 Redis Session Timeline
 │                                │  3. 触发 SalesAgent 决策
 │                                │  4. LLM 判断 → 生成 Action
 │                                │  5. Action 入队 Dispatcher
 │                                │  6. 三重验证
 │                                │  7. 执行：Redis Publish
 │◀── WebSocket: show_card ──────│  8. 前端收到弹窗卡片数据
 │                                │
 │─── 用户反馈 (dismiss/CTA) ───▶│  9. 记录 USER_FEEDBACK 事件
```

### 7.3 事件分析 Agent 流

```
后端规范化层                   openai_agents
 │                                │
 │─── POST /events/analyze ──────▶│  1. 接收 ConsumerEventStream
 │                                │  2. EventAnalysisAgent 运行
 │                                │  3. 分析行为模式
 │                                │  4. 查询用户画像+动作历史
 │                                │  5. LLM 决策
 │◀── EventAnalysisResponse ─────│  6. 返回分析结果 + 动作
 │                                │  7. 动作写入 action_log
 │                                │  8. 低风险：自动执行
 │                                │     高风险：pending_approval
```

### 7.4 商家审批流

```
商家 Admin 看板              后端
 │                            │
 │─── GET /actions/pending ──▶│  查询待审批动作列表
 │◀── actions[] ──────────────│
 │                            │
 │─── POST /approve ─────────▶│  审批通过 → 触发实际发送
 │   或 POST /reject ────────▶│  审批拒绝
```

---

## 8. 前端开发 Checklist

### Chatbot 聊天窗口

- [ ] 聊天窗口容器（展开/收起动画）
- [ ] 消息气泡组件（支持打字机效果，text + message 事件）
- [ ] 工具调用状态组件（tool_call → loading 态）
- [ ] 产品卡片组件 (product_cards)
- [ ] 变体选择器组件 (variant_selector) — 色块 + 尺码
- [ ] 折扣卡片组件 (discount_card)
- [ ] 评价卡片组件 (review_card)
- [ ] 捆绑优惠卡片组件 (bundle_card)
- [ ] 结账卡片组件 (checkout_card) — 跳转按钮
- [ ] 购物车确认卡片组件 (checkout_summary) — 商品列表 + 确认
- [ ] Agent 转接提示组件 (handoff)
- [ ] 转人工提示组件 (human_handoff)
- [ ] HITL 审批 UI (approval_required) — 确认/拒绝
- [ ] 错误提示组件 (error)
- [ ] SSE 事件解析器 + 状态管理
- [ ] 对话历史加载 (GET /chat/{session_id}/history)

### Admin 仪表盘

- [ ] 数据概览卡片（总事件、访客、收入、订单）
- [ ] 事件分布图表（按类型柱状图）
- [ ] 转化漏斗图
- [ ] 热门商品排行
- [ ] 最近事件列表
- [ ] WebSocket 实时更新
- [ ] 待审批动作列表 + 审批/拒绝操作

### 弹窗卡片

- [ ] 卡片容器组件（弹窗/滑入动画、关闭按钮）
- [ ] 优惠券卡片 — 4 种交互样式 (direct / spin / grid9 / scratch)
- [ ] 商品推荐卡片 — 横向滚动商品列表
- [ ] 智能助手消息 — 气泡 + 快捷回复按钮
- [ ] 倒计时卡片 — 动态倒计时
- [ ] 反馈奖励卡片 — 1-3 个问卷问题
- [ ] 免运费提醒 — 进度条 + 差额
- [ ] 购物车付款提醒 — 金额 + 付款按钮
- [ ] 防骚扰逻辑（30 分钟窗口 + 2 次关闭静默）
- [ ] WebSocket 连接 + 消息解析

### 前端埋点

- [ ] behavior-tracker.js 埋点脚本集成
- [ ] 8 种事件采集 + 上报
- [ ] Shopify Web Pixel 注册与配置
- [ ] Webhook 接收端（carts/create, carts/update, checkouts/create, orders/create）

### API 对接

- [ ] Chatbot SSE 流解析
- [ ] HITL 审批接口调用
- [ ] 购物车状态同步 (sync-cart)
- [ ] 事件上报 (POST /api/events)
- [ ] 事件流分析 (POST /events/analyze)
- [ ] 商家审批接口 (approve/reject)
