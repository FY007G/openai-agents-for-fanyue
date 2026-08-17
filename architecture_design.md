# AI Sales Chatbot — Agent Service Architecture Design

> Based on OpenAI Agents SDK | E-commerce Scenario | 2-Agent Architecture

---

## 0. Current Implementation Status

本文档描述完整的 2-Agent 架构设计。当前代码实现了 **Phase 1 (MVP) + Phase 2 + Phase 3A + Phase 3B (stubs) + Session Persistence**，以下标注各部分的实现状态：

| Section | 当前状态 | 说明 |
|---------|----------|------|
| Intent Router | ✅ 已实现 | regex-only，仅首轮执行，未命中默认 shopping，误路由由 Agent handoff 纠正 |
| SalesAgent | ✅ 已实现（8+1 tools） | product_search, best_seller (Shopify GraphQL GMV), add_to_cart (Storefront Cart API), discount_query, update_user_profile, checkout (Storefront checkoutUrl), bundle_query (discount-based), transfer_to_human, query_service_info (as_tool) |
| ServiceAgent | ✅ 已实现（9+1 tools） | order_query, shipping_query, return_query, return_tool (HITL), policy_query, knowledge_search (hybrid RAG), list_knowledge_files, read_knowledge_document, transfer_to_human, query_shopping_options (as_tool) |
| Handoffs / Agent-as-Tool | ✅ 已实现 | 双向 Handoff + 双向 Agent-as-Tool |
| Session | ✅ 已实现 | SQLiteSession + Redis persistence (with in-memory fallback) |
| Streaming (SSE) | ✅ 已实现 | 15 种事件类型（含 handoff, human_handoff, error, approval_required, discount_card, bundle_card, review_card, checkout_card, variant_selector） |
| Guardrails | ✅ 已实现 | 2 input + 3 output guardrails + PII 预处理 (redact_pii) |
| User Profile | ✅ 已实现 | SQLite-backed UserProfileStore + update_user_profile tool |
| Checkout (HITL) | ✅ 已实现 | Storefront Cart checkoutUrl (requires add_to_cart first) + needs_approval + /chat/approve endpoint |
| Shopify Webhook | ✅ 已实现 | /webhook/shopify + HMAC verification + orders/create → profile update |
| Chat History | ✅ 已实现 | GET /chat/{session_id}/history → SQLiteSession.get_items() |
| Knowledge Upload | ✅ 已实现 | POST /admin/knowledge/upload → file save (indexing deferred) |
| Redis Persistence | ✅ 已实现 | Context + HITL + agent tracker; in-memory fallback when Redis unavailable |

---

## 1. Product Requirements Summary

### 1.1 Core Scenarios (5 Phases)

| Phase | Scenario | Core Capability |
|-------|----------|-----------------|
| **Phase 1: Intent Recognition** | Shopping / Order & After-sales / Policy / Off-topic chat | Intent classification, fuzzy query understanding, multi-turn clarification |
| **Phase 2: Shopping Need Collection** | Clear need / Fuzzy with category / Fuzzy without category / Discount query / Social proof / Constraint-based / Comparison / Recommendation / Knowledge inquiry / User profiling | Need structuring, multi-turn constraint collection, preference learning |
| **Phase 3: Product Recommendation** | Filter + sort + explain | Personalized recommendation, cross-sell/up-sell, bundle recommendation |
| **Phase 3 (continued): Purchase Guidance** | Add-to-cart / Checkout / Return | SKU confirmation, variant selection, cart management, checkout link |
| **Phase 4: Shipping & Logistics** | Order tracking / Logistics tracking | Real-time status query, abnormal status detection |
| **Phase 5: After-sales** | Return/exchange / Negative emotion handling | Policy-based resolution, emotion de-escalation |

### 1.2 Knowledge Sources

| Source | Type | Access Method |
|--------|------|---------------|
| Shopify Store Data | Structured (products, orders, inventory, prices, discounts) | Shopify Admin API (real-time) |
| Shopify Web Scraping | Semi-structured (product descriptions, images, highlights) | Web scraper → Vector DB |
| Merchant Uploaded Docs | Unstructured (PDF, DOC, FAQ, brand story, policies) | Upload → RAG pipeline |
| User Profile & Preferences | Structured (demographics, browsing, purchase history) | Internal DB |
| Chat Context | Semi-structured (conversation history, session state) | Session Memory |

### 1.3 Tools Required (13+)

1. Product Search Tool
2. Order Query Tool
3. Logistics Query Tool
4. Return/Exchange Query Tool
5. Policy Query Tool
6. Best-seller Tool
7. Discount Query Tool
8. Bundle Query Tool
9. Sales Query Tool
10. Add-to-cart Tool
12. Checkout Tool
13. Return Tool
14. User Profile Update Tool

---

## 2. Agent Architecture

### 2.1 Design Rationale: 2 Agents + 1 Router

Why eliminate the GeneralAgent and consolidate to 2 agents:

1. **GeneralAgent's "chit-chat + shopping steering" is just pre-shopping.** Its inevitable outcome is always entering SalesAgent. Merging it into SalesAgent's "GREETING" stage eliminates one handoff entirely.
2. **Shopping flow is sequential, not parallel.** Need discovery → search → recommendation → purchase is a single continuous conversation. Splitting it across multiple agents means repeated handoffs for one progressive flow.
3. **Tool count is manageable.** SalesAgent has ~8 tools, ServiceAgent ~5 — both within the SDK's recommended <10 per namespace.
4. **Only 1 handoff boundary.** SalesAgent ↔ ServiceAgent is the only handoff in the system. Minimizes token waste, latency, and state management complexity.

### 2.2 Agent Topology

**当前实现（Phase 2）：**

```
                User Message
                     │
                     ▼
            ┌──────────────────┐
            │  Intent Router   │  ◄── regex-only, service rules first
            │                  │      2-class: shopping / service
            └────────┬─────────┘
                     │
         ┌───────────┴───────────┐
         ▼                       ▼
┌──────────────┐         ┌──────────────┐
│  SalesAgent  │◄───────▶│ ServiceAgent │
│              │ Handoff │              │
│ Greeting &   │         │ Order Query  │
│  Steering    │         │ Logistics    │
│ Need         │         │ Return/      │
│  Discovery   │         │  Exchange    │
│ Product      │         │ Policy & FAQ │
│  Search      │         │              │
│ Recommend    │         │              │
│ Cart &       │         │              │
│  Checkout    │         │              │
└──────────────┘         └──────────────┘
```

### 2.3 Intent Router (Regex Classifier)

Not a full Agent — a lightweight pre-processing layer that runs **before** entering any agent.

**当前实现：Regex-only 路由**

| Approach | Latency | Cost | Accuracy |
|----------|---------|------|----------|
| **Regex matching** | <5ms | Free | 100% for matched patterns |

Regex 先匹配明确的 service 关键词（退货、退款、物流、订单号等），命中则路由到 ServiceAgent（confidence 0.9）。再匹配 shopping 关键词，命中则路由到 SalesAgent（confidence 0.95）。未命中任何规则的查询默认路由到 SalesAgent（confidence 0.5），SalesAgent 可通过 handoff 纠正误路由。

**仅在首轮对话执行 Router**：第 2 轮起已有 Agent 分配，无需再路由。意图切换由 Agent 自行判断，通过 Handoff 机制完成。

**为什么去掉 LLM fallback：** LLM 路由频繁失败（503 高负载、JSON 解析错误、限流），而 SalesAgent 已有完整的 handoff + as_tool 机制可以纠正误路由，多一个 turn 的代价远小于 LLM 路由失败带来的静默降级。

**Intent classes:**

| Intent | Route to | Example |
|--------|----------|---------|
| `shopping` | SalesAgent | "I'm looking for a gift for my mom", "Do you have red dresses?", "Hi there!", "Just browsing" |
| `service` | ServiceAgent (Phase 2+) | "Where is my order?", "I want to return this", "What's your return policy?" |

> **Phase 2 现状：** `service` 意图路由到 ServiceAgent；`shopping` 意图路由到 SalesAgent。每个 session 跟踪 `current_agent`，handoff 后自动更新。

**Why `shopping` absorbs `general` (off-topic):**
- Off-topic chat ("Hi!", "Tell me a joke") is handled by SalesAgent's GREETING stage — the agent responds naturally and steers toward shopping within 1-2 turns.
- This avoids a separate handoff just for greeting → shopping, which would happen in virtually every conversation.
- The only "cost" is that SalesAgent receives a few messages that are pure chit-chat, but gemini/gemini-3.5-flash handles this trivially within its existing routine.

**Entity extraction:**

Router 不提取实体。实体信息（order_id, color, size 等）由 Agent 通过工具调用和 LLM 理解自行从用户消息中获取，无需预提取注入。

```python
class RouterResult(BaseModel):
    intent: Literal["shopping", "service"]
    confidence: float  # if < 0.7, default to SalesAgent (shopping is the primary flow)
```

**Low-confidence fallback:** If confidence < 0.7, default to SalesAgent (the primary flow). SalesAgent's GREETING stage can naturally redirect to ServiceAgent via handoff if needed. This is safer than mis-routing to ServiceAgent for what turns out to be a shopping query.

### 2.4 Agent Definitions

#### 2.4.1 SalesAgent (销售智能体)

- **Role**: Handles the complete shopping lifecycle — from greeting & chit-chat to checkout. Also absorbs the "general/off-topic" conversation that was previously handled by a separate GeneralAgent.
- **Tools (Phase 1 — 当前实现)**: product_search, best_seller, add_to_cart, `query_service_info` (as_tool)
- **Tools (Phase 2+ — 已实现)**: discount_query, bundle_query, checkout, update_user_profile, transfer_to_human
- **Tools (计划 — Phase 3C+)**: sales_query (Shopify Analytics 受限; best_seller 已提供相对热度信号)
- **Handoffs to**: ServiceAgent (when user's primary focus shifts away from shopping). Phase 2 已实现。
- **Model**: gemini/gemini-3.5-flash via LiteLLM (complex multi-turn orchestration requires strong instruction following)

**Structured Routine (embedded in dynamic instructions):**

```
# SalesAgent Routine

## Stage Detection
At each turn, determine which stage the conversation is in:
1. GREETING - User is saying hi, chatting, or browsing without clear intent
2. NEED_DISCOVERY - User has a shopping need but hasn't provided enough info
3. SEARCH - Ready to search products
4. RECOMMEND - Results available, need to filter/sort/explain
5. COMPARE - User is comparing specific products
6. PURCHASE - User is ready to buy

## GREETING Routine
1. Respond naturally to the user's message (hi, chit-chat, jokes, etc.)
2. Within 1-2 turns, gently steer toward shopping:
   - "By the way, we have some great new arrivals..."
   - "If you're looking for something specific, I can help you find it!"
3. If user shows any shopping interest → transition to NEED_DISCOVERY
4. If user mentions orders/returns/policy:
   - Quick question → call query_service_info (as_tool)
   - Detailed inquiry or primary focus shifted → hand off to ServiceAgent
5. Use best_seller tool to show popular items if the user is "just browsing"

## NEED_DISCOVERY Routine
1. If the user's need is clear: extract search criteria, proceed to SEARCH
2. If the need is fuzzy:
   a. Identify the core category (gift? bag? perfume?)
   b. Ask the user to choose between options (not open-ended questions)
   c. Collect: budget, usage, recipient, style, color, size
   d. Update user profile with any revealed preferences (Phase 3: 需 update_user_profile tool)
3. If the user has no clear shopping intent: show best-sellers + current discounts

## SEARCH Routine
1. Convert collected needs into structured search filters
2. Call product_search tool
3. If too many results: suggest narrower filters
4. If no results: suggest alternatives or broaden search
5. Proceed to RECOMMEND

## RECOMMEND Routine
1. Sort results by relevance to user needs
2. If user profile exists, prioritize matching preferences
3. Check for applicable discounts and bundles
4. Generate recommendation explanations (why this product fits)
5. If comparing: call product_search for both products, generate comparison

## PURCHASE Routine
1. Confirm the final product and variant (color, size, etc.)
2. Call add_to_cart
3. After cart confirmation, inform user about checkout
4. If user hesitates: provide urgency signals (stock level, discount expiry)
```

#### 2.4.2 ServiceAgent (客服智能体)

> **当前状态：✅ 已实现** — Phase 2 完成。6 个工具 + 1 个 agent-as-tool + handoff to SalesAgent。

- **Role**: Handles all post-purchase and policy inquiries.
- **Tools (已实现)**: order_query, shipping_query, return_query, return_tool, policy_query (Shopify REST), knowledge_search (hybrid RAG), list_knowledge_files, read_knowledge_document, transfer_to_human, `query_shopping_options` (as_tool)
- **Handoffs to**: SalesAgent (when user's primary focus shifts to shopping)
- **Model**: gemini/gemini-3.5-flash via LiteLLM (emotion handling and multi-system orchestration require nuance)

**Structured Routine:**

```
# ServiceAgent Routine

## Order & Logistics Query
1. Check if order_id or tracking_number is available (from context or ask user)
2. If missing: ask user to provide (order number, email, or tracking number)
3. Call the appropriate query tool
4. Format result as a card (order status / logistics timeline)
5. Detect anomalies (delayed, failed delivery) and proactively explain

## Return / Exchange
1. First check return policy via policy_query
2. If return is allowed:
   a. Collect necessary info (reason, photos if needed)
   b. For self-service stores: call return_tool (requires approval)
   c. For non-self-service: provide merchant email
3. If return is not allowed: empathize, explain policy, offer alternatives

## Policy & FAQ Query
1. Call policy_query for store policies (Shopify REST /policies.json), or faq_search (ES BM25) for common Q&A
2. If answer found: respond with source attribution
3. If no answer found: explicitly state "I don't have that information"
4. Offer to connect to human support

## Negative Emotion Handling
1. ALWAYS acknowledge emotion first, before solving the problem
2. Validate the customer's feelings
3. Collect detailed information (which product, what issue)
4. Then provide the solution based on policy

## Off-topic / Shopping Intent Detection
If user goes off-topic or shows shopping interest:
- Quick product question while handling a service issue → call query_shopping_options (as_tool)
  Example: "I want to return this and buy the red one instead" → as_tool to get red version info
- Primary focus has shifted to shopping → hand off to SalesAgent
  Example: "Forget the return, show me what's new this week"

## Natural Shopping Transitions (after service resolution)
After resolving a service issue, proactively offer shopping help:
- After return: "Would you like to see similar items or alternatives?"
- After order status: "While you wait, check out our new arrivals!"
These transitions use as_tool first; only hand off if the user engages deeply with shopping.
```

### 2.5 Context Model

```python
class AgentContext(BaseModel):
    """Shared context across both agents in a conversation."""

    # Customer identity
    customer_id: str | None = None
    customer_email: str | None = None
    customer_name: str | None = None

    # Shopify store
    shop_name: str | None = None

    # Shopping session state (for SalesAgent)
    current_product_id: str | None = None
    current_variant_id: str | None = None
    collected_needs: dict[str, Any] = {}  # budget, category, style, color, size, etc.
    conversation_stage: str = "greeting"  # greeting | need_discovery | search | recommend | compare | purchase
    saved_shopping_state: dict[str, Any] | None = None  # preserved across handoffs

    # Order context (for ServiceAgent — Phase 2)
    order_id: str | None = None
    tracking_number: str | None = None

    # User profile snapshot (for personalization, loaded from DB at session start)
    user_profile: dict[str, Any] = {}  # style, budget, preferences, region, purchase_history

    # Router metadata
    initial_intent: str | None = None  # set by intent router (first turn only)

    # Conversation metadata
    conversation_id: str | None = None
    language: str = "en"  # "en" or "zh"

    # UI payload: structured data for frontend rendering (not consumed by LLM)
    # Incrementally merged; capped at 50 entries to prevent unbounded growth
    ui_products: list[dict[str, Any]] = []
```

**Key design decisions:**

1. **`conversation_stage`** defaults to `"greeting"` and is managed by SalesAgent. The GREETING stage absorbs the former GeneralAgent's role. This allows the dynamic instructions to adapt based on stage.
2. **`saved_shopping_state`** is critical for cross-agent handoff resilience. When SalesAgent hands off to ServiceAgent, it saves its current stage/product/needs. When ServiceAgent hands back, SalesAgent restores the state and can seamlessly resume.
3. **`user_profile`** is a snapshot loaded at conversation start and updated during the conversation. It's not the source of truth — the User DB is — but it avoids a DB call on every turn.

### 2.6 Inter-Agent Collaboration Design

> **当前状态：✅ 已实现** — Phase 2 完成。双向 Handoff + 双向 Agent-as-Tool。

SalesAgent 和 ServiceAgent 之间的协作需要覆盖两类截然不同的场景：

| 场景类型 | 例子 | 特征 | 正确模式 |
|----------|------|------|----------|
| **意图切换** | "不买了，先查下我订单到哪了" | 用户主要关注点转移，原 agent 暂时不再主导 | **Handoff** |
| **辅助查询** | "这个产品的退货政策是什么？确认了我再买" | 用户仍处于购物流程中，只需要对方 agent 提供一个信息片段 | **Agent-as-Tool** |

只用 Handoff 无法优雅地处理辅助查询场景——如果 SalesAgent 把控制权交给 ServiceAgent 查退货政策，ServiceAgent 回答完还得再 Handoff 回来，两次 Handoff 的 token 成本和延迟只为了一条政策信息。而 Agent-as-Tool 模式下 SalesAgent 始终保持控制权，只是"调用" ServiceAgent 获取答案后继续自己的流程。

#### 2.6.1 Dual-Pattern Architecture

```
SalesAgent                                    ServiceAgent
    │                                              │
    │  ──── Handoff ────▶  (意图切换时)  ────────▶  │
    │  ◀──── Handoff ────  (意图回切时)  ◀────────  │
    │                                              │
    │  ════ as_tool ═════▶ (辅助查询时)  ────────▶  │
    │  ◀═══ tool_result ═  (返回结果)    ◀────────  │
    │         SalesAgent 继续主导对话                 │
```

#### 2.6.2 Handoff（意图切换）

> **当前状态：✅ 已实现** — Phase 2 完成。在 `app.py` 中通过 `handoff()` + `on_handoff` 回调实现。

**触发时机：** 用户的主要关注点发生了转移。

| From | To | Trigger | on_handoff Action |
|------|----|---------|-------------------|
| Router → SalesAgent | `intent=shopping` | Set `initial_intent` |
| Router → ServiceAgent | `intent=service` | Set `initial_intent` |
| SalesAgent → ServiceAgent | 用户关注点转移到售后/政策 | `save_shopping_state()` 保存当前购物阶段到 `saved_shopping_state` |
| ServiceAgent → SalesAgent | 用户关注点转移到购物 | 如果 `saved_shopping_state` 存在，恢复 `conversation_stage` |

**Handoff 实现：**

```python
async def on_handoff_to_service(context: RunContextWrapper[AgentContext], input: HandoffInput) -> None:
    """SalesAgent → ServiceAgent: 保存当前购物状态，以便回切时恢复"""
    context.context.saved_shopping_state = {
        "stage": context.context.conversation_stage,
        "product_id": context.context.current_product_id,
        "variant_id": context.context.current_variant_id,
        "collected_needs": context.context.collected_needs.copy(),
    }
    # 将 handoff input 中提取的实体写入 context
    if input.order_id:
        context.context.order_id = input.order_id

async def on_handoff_to_sales(context: RunContextWrapper[AgentContext]) -> None:
    """ServiceAgent → SalesAgent: 恢复之前保存的购物状态"""
    if context.context.saved_shopping_state:
        state = context.context.saved_shopping_state
        context.context.conversation_stage = state["stage"]
        context.context.current_product_id = state["product_id"]
        context.context.current_variant_id = state["variant_id"]
        context.context.collected_needs = state["collected_needs"]
        context.context.saved_shopping_state = None
    else:
        context.context.conversation_stage = "greeting"  # 全新开始

# Handoff with structured input (SalesAgent → ServiceAgent)
class HandoffToServiceInput(BaseModel):
    """SalesAgent 传递给 ServiceAgent 的结构化信息"""
    reason: str  # handoff 原因，如 "order_query", "return_request", "policy_question"
    order_id: str | None = None
    tracking_number: str | None = None
    product_id: str | None = None  # 与退货关联的商品 ID

sales_agent = Agent(
    name="SalesAgent",
    handoffs=[
        handoff(
            service_agent,
            on_handoff=on_handoff_to_service,
            input_type=HandoffToServiceInput,
            tool_name_override="transfer_to_service_agent",
            tool_description_override=(
                "Transfer to service agent for order tracking, logistics, returns, "
                "exchanges, or policy questions. Use this when the user's PRIMARY "
                "focus has shifted away from shopping to a service matter."
            ),
            input_filter=remove_all_tools,  # 避免 ServiceAgent 看到 SalesAgent 的 tool call 细节
        ),
    ],
)

service_agent = Agent(
    name="ServiceAgent",
    handoffs=[
        handoff(
            sales_agent,
            on_handoff=on_handoff_to_sales,
            tool_name_override="transfer_to_sales_agent",
            tool_description_override=(
                "Transfer to sales agent when the user's focus has shifted to "
                "shopping, product browsing, or when they want to continue a "
                "previous shopping conversation."
            ),
            input_filter=remove_all_tools,
        ),
    ],
)
```

**关键设计：`saved_shopping_state`**

用户在购物途中切换到售后（"这个产品退货政策是什么"），ServiceAgent 处理完后用户说"好的，那我继续买"，Handoff 回 SalesAgent 时能恢复到之前的阶段。如果没有这个机制，SalesAgent 会丢失购物进度。

#### 2.6.3 Agent-as-Tool（辅助查询）

> **当前状态：✅ 已实现** — Phase 2 完成。`service_as_tool` + `sales_as_tool` 在 `app.py` 中创建并追加到对应 agent 的 tools 列表。

**触发时机：** 一个 agent 需要另一个 agent 提供信息，但不放弃对话主导权。

```python
# ServiceAgent 作为 SalesAgent 的工具 — 用于"购物中需要政策/售后信息"的场景
service_as_tool = service_agent.as_tool(
    tool_name="query_service_info",
    tool_description=(
        "Query service-related information WITHOUT leaving the shopping flow. "
        "Use this when the user asks a quick service question but is clearly "
        "still in a shopping context. Examples: 'What's the return policy for this?', "
        "'How long is the warranty?', 'Can I exchange this for a different size?'. "
        "The user will continue shopping after getting the answer."
    ),
)

# SalesAgent 作为 ServiceAgent 的工具 — 用于"售后中自然引导购物"的场景
sales_as_tool = sales_agent.as_tool(
    tool_name="query_shopping_options",
    tool_description=(
        "Query shopping-related options WITHOUT leaving the service flow. "
        "Use this when the user mentions wanting to buy something while "
        "handling a service issue. Examples: 'I want to return this and buy "
        "the red one instead', 'Are there any discounts on similar items?'. "
        "Returns product recommendations without transferring the conversation."
    ),
)
```

**最终 Agent 注册：**

**Phase 1（初始实现，已升级）：**

```python
# Phase 1 的 SalesAgent 已升级至 Phase 2：
# - tools 中加入了 query_service_info (as_tool)
# - handoffs 中加入了 handoff(service_agent, ...)
```

**Phase 2（已实现）：**

```python
# 在 app.py 中创建 agents 后，追加 cross-references
# SalesAgent: + query_service_info (as_tool) + handoff to ServiceAgent
# ServiceAgent: + query_shopping_options (as_tool) + handoff to SalesAgent

sales_agent = Agent(
    name="SalesAgent",
    tools=[
        product_search, best_seller, add_to_cart,
        discount_query, checkout, update_user_profile,
        bundle_query, transfer_to_human,
        query_service_info,  # 辅助查询：不离开购物流程
    ],
    handoffs=[
        handoff(service_agent, ...),  # 意图切换：转移控制权
    ],
)

service_agent = Agent(
    name="ServiceAgent",
    tools=[
        order_query, shipping_query, return_query, return_tool,
        policy_query, knowledge_search, list_knowledge_files,
        read_knowledge_document, transfer_to_human,
        query_shopping_options,  # 辅助查询：不离开售后流程
    ],
    handoffs=[
        handoff(sales_agent, ...),  # 意图切换：转移控制权
    ],
)
```

#### 2.6.4 场景路由决策表

SDK 的 LLM 根据 `tool_description` 和 `handoff_description` 自行选择 handoff 还是 as_tool。但 instructions 中必须明确指导 LLM 的判断逻辑：

```
## When to HAND OFF vs. USE AS TOOL

HAND OFF (transfer control) when:
- The user's PRIMARY focus has clearly shifted to a different domain
- The user will likely need multiple turns with the other agent
- Example: "Forget about shopping, where's my order?" → handoff to ServiceAgent

USE AS TOOL (stay in control) when:
- The user asks a quick question from the other domain but is clearly still shopping
- The answer is a single piece of information that won't change the conversation direction
- Example: "Can I return this if it doesn't fit?" → call query_service_info, then continue shopping
```

#### 2.6.5 典型跨 Agent 场景流程

**场景 1：购物中途查政策（as_tool）**

```
User: "这个手机壳可以退货吗？"
SalesAgent: [调用 query_service_info("return policy for phone cases")]
           → ServiceAgent 返回: "Phone cases can be returned within 30 days..."
SalesAgent: "是的，这款手机壳支持30天内退货。您要下单吗？"
           → 对话仍在 SalesAgent，购物进度未中断
```

**场景 2：购物中途转向售后（handoff）**

```
User: "算了先不买了，我上次买的东西到哪了？"
SalesAgent: [save_shopping_state → handoff to ServiceAgent]
           → saved: {stage: "purchase", product_id: "xxx"}
ServiceAgent: "让我查一下您的订单..." [调用 order_query]
User: "好的，那我继续买刚才那个壳吧"
ServiceAgent: [handoff to SalesAgent, on_handoff 恢复 saved_shopping_state]
SalesAgent: [恢复到 purchase 阶段] "好的，继续为您结算这款手机壳？"
```

**场景 3：退货后购买替代品（handoff + as_tool 混合）**

```
User: "我要退掉蓝色的裙子"
Router → ServiceAgent
ServiceAgent: [处理退货]
User: "有没有红色的同款？"
ServiceAgent: [调用 query_shopping_options("same dress in red")]
           → SalesAgent 返回: "Red version available, $49.99"
ServiceAgent: "红色同款有货，$49.99。需要我帮您下单吗？"
User: "好的"
ServiceAgent: [handoff to SalesAgent, on_handoff 设置 collected_needs]
SalesAgent: [直接进入 purchase 阶段]
```

**场景 4：混合意图（单条消息包含两个领域）**

```
User: "我上次的订单到哪了？顺便看看你们有什么新到的包包"
Router: intent=service（售后优先，因为存在明确的售后需求）
ServiceAgent: [处理订单查询]
User: "好的，那包包呢？"
ServiceAgent: [检测到购物意图] → handoff to SalesAgent
SalesAgent: [展示新到包包]
```

#### 2.6.6 Handoff Input Filter 策略

| Filter | 何时使用 | 目的 |
|--------|---------|------|
| `remove_all_tools` | 所有 handoff | 避免接收 agent 看到前一个 agent 的 tool call 细节，减少 token 和混淆 |
| Custom filter | 高级场景 | 可选择性保留部分上下文（如保留最近的用户消息摘要） |

对于 as_tool 调用，不需要 input filter——因为被调用的 agent 不接收对话历史，只接收构造的 input。

### 2.7 Dynamic Instructions

Each agent uses dynamic instructions (a function) instead of a static string, so the prompt can adapt based on context:

```python
def sales_agent_instructions(context: RunContextWrapper[AgentContext], agent: Agent) -> str:
    ctx = context.context
    stage = ctx.conversation_stage
    profile = ctx.user_profile
    initial_intent = ctx.initial_intent

    return f"""{RECOMMENDED_PROMPT_PREFIX}
You are a helpful shopping assistant for {ctx.shop_name or 'our store'}.

## Current Stage: {stage}
## User Profile: {json.dumps(profile) if profile else 'Not available'}
## Initial Intent: {initial_intent or 'Not set'}

{SALES_ROUTINE}

IMPORTANT RULES:
- Always check variant stock status (in_stock field) before recommending or adding to cart
- Never recommend out-of-stock variants
- CRITICAL: Every time you mention a specific product, include its product_id in parentheses
"""
```

> **ServiceAgent dynamic instructions** 已在 Phase 2 实现，注入用户画像、订单 ID、提取的实体等上下文。

This ensures:
- SalesAgent knows what stage the conversation is in (including GREETING for chit-chat)
- User profile is always available in the prompt for personalization

---

## 3. Tool Design

### 3.1 Tool Registry

**已实现（Phase 1 + Phase 3A + Phase 3B stubs）：**

| Tool | Agent | API Source | Type | HITL | 状态 |
|------|-------|------------|------|------|------|
| **product_search** | SalesAgent | **ES (ProductSearchClient)** | Search | No | ✅ 已实现（复用 sales_agent） |
| **best_seller** | SalesAgent | **Shopify GraphQL (GMV 排行)** | Query | No | ✅ 已实现（Shopify get_top_selling_product_ids + get_products_by_ids） |
| **add_to_cart** | SalesAgent | Shopify Storefront Cart API | Action | No | ✅ 已实现（Storefront cartCreate/cartLinesAdd） |
| **discount_query** | SalesAgent | ShopifyClient.get_discounts (GraphQL) | Query | No | ✅ 已实现 |
| **checkout** | SalesAgent | Storefront Cart checkoutUrl / Cart Permalink | Action | No | ✅ 已实现（生成 checkout URL，无需 HITL） |
| **update_user_profile** | SalesAgent | UserProfileStore (SQLite) | Action | No | ✅ 已实现 |
| **bundle_query** | SalesAgent | ShopifyClient.get_discounts (多品折扣过滤) | Query | No | ✅ 已实现（基于 discount 数据推断 bundle） |
| **transfer_to_human** | SalesAgent | Context.human_handoff + SSE | Action | No | ✅ 已实现 |

**计划实现（Phase 3C+）：**

| Tool | Agent | API Source | Type | HITL | 复用 |
|------|-------|------------|------|------|------|
| **sales_query** | SalesAgent | Shopify Analytics (aggregated only) | Query | No | 新开发 |

**已实现（Phase 2 — ServiceAgent 工具）：**

| Tool | Agent | API Source | Type | HITL | 状态 |
|------|-------|------------|------|------|------|
| **order_query** | ServiceAgent | ShopifyClient.get_order / list_orders (REST) | Query | No | ✅ 已实现 |
| **shipping_query** | ServiceAgent | ShopifyClient.get_fulfillments (REST) + 17track API | Query | No | ✅ 已实现 |
| **return_query** | ServiceAgent | ShopifyClient.get_refunds (REST) | Query | No | ✅ 已实现 |
| **return_tool** | ServiceAgent | ShopifyClient.create_refund (REST) | Action | **Yes** | ✅ 已实现 |
| **policy_query** | ServiceAgent | ShopifyClient.get_policies (REST /policies.json) | Query | No | ✅ 已实现 |
| **knowledge_search** | ServiceAgent | KnowledgeBaseManager (ES hybrid RAG) | RAG | No | ✅ 已实现 |
| **list_knowledge_files** | ServiceAgent | 文件系统遍历 (KNOWLEDGE_UPLOAD_DIR) | Query | No | ✅ 已实现 |
| **read_knowledge_document** | ServiceAgent | 文件系统读取 (md/txt/csv/pdf/docx) | Query | No | ✅ 已实现 |
| **transfer_to_human** | ServiceAgent | Context.human_handoff + SSE | Action | No | ✅ 已实现 |
| **query_shopping_options** | ServiceAgent | (SalesAgent.as_tool) | Agent-as-Tool | No | ✅ 已实现 |
| **query_service_info** | SalesAgent | (ServiceAgent.as_tool) | Agent-as-Tool | No | ✅ 已实现 |

**复用说明：**
- `product_search`：复用 `ProductSearchClient`，封装为 SDK `@function_tool`，保留 BM25/Hybrid/Rerank/双语搜索全部能力
- `faq_search`：**已替换为 knowledge_search**。原 faq_search (ES BM25) 已废弃，现在使用 KnowledgeBaseManager 的 hybrid_search 实现更全面的知识检索
- `policy_query`：**未复用 KnowledgeBaseManager**，改为直接调用 Shopify REST `/policies.json` 获取结构化政策数据。FAQ 查询则通过 `faq_search`（ES BM25）实现

### 3.2 Tool Implementation Pattern

#### 3.2.1 复用工具：product_search（封装 ProductSearchClient）

```python
@function_tool
async def product_search(
    context: RunContextWrapper[AgentContext],
    query: str | None = None,
    color: str | None = None,
    size: str | None = None,
    price_min: float | None = None,
    price_max: float | None = None,
    sort_by: str | None = None,  # price_asc | price_desc | None (relevance)
    limit: int = 10,
) -> str:
    """Search products in the Shopify store.

    Args:
        query: Free-text search query (e.g., "iPhone case")
        color: Color filter
        size: Size filter
        price_min: Minimum price filter
        price_max: Maximum price filter
        sort_by: Sort order (price_asc, price_desc, or None for relevance)
        limit: Max number of results
    """
    client = get_product_search_client()
    shop_name = context.context.shop_name or ""

    result = await client.search(
        shop_name=shop_name,
        query=query,
        color=color,
        size=size,
        price_min=price_min,
        price_max=price_max,
        sort_by=sort_by,
        limit=limit,
        user_query=query,
    )

    # Store structured ProductCard data on context for SSE streaming
    context.context.ui_products = [_product_to_card(p) for p in result.get("products", [])]

    # Return text summary for the LLM
    return format_product_results(result)
```

#### 3.2.2 已实现工具：policy_query（Shopify REST /policies.json）

> **实际实现：** `policy_query` 使用 Shopify REST API `/admin/api/2025-01/policies.json` 而非 ES KnowledgeBaseManager 的 RAG 检索。这与原设计不同——原计划通过 KnowledgeBaseManager 的 hybrid_search 实现政策查询，但实际实现直接从 Shopify 获取结构化政策数据，更准确且无需向量检索。FAQ 查询则继续使用 ES BM25 检索（`faq_search` 工具）。

```python
@function_tool
async def policy_query(
    context: RunContextWrapper[AgentContext],
    policy_type: str = "all",
) -> str:
    """Query store policies (return, shipping, privacy, terms).

    Args:
        policy_type: Type of policy — "return", "shipping", "privacy", "terms", or "all".
    """
    client = get_shopify_client()
    result = await client.get_policies()
    # Filter by type and format response
```

#### 3.2.3 已实现工具：add_to_cart（Storefront Cart API）

> **当前状态：** add_to_cart 已完整实现 Shopify Storefront Cart API 接入。首次调用时创建 Cart（`cartCreate`），后续调用追加行项目（`cartLinesAdd`）。Cart ID 存储在 `context.cart_id` 中。

```python
@function_tool
async def add_to_cart(
    context: RunContextWrapper[AgentContext],
    variant_id: str,
    quantity: int = 1,
) -> str:
    """Add a product variant to the shopping cart.

    Args:
        variant_id: Product variant ID to add to cart (Shopify GID format).
        quantity: Quantity to add (default 1).
    """
    client = await get_shopify_client_async(context.context.shop_name)
    if context.context.cart_id:
        # Cart already exists — add line to it
        result = await client.cart_lines_add(
            cart_id=context.context.cart_id,
            merchandise_id=variant_id,
            quantity=quantity,
        )
    else:
        # First item — create a new cart
        result = await client.cart_create(
            merchandise_id=variant_id,
            quantity=quantity,
        )
        context.context.cart_id = result["cart_id"]
    # ... format and return cart summary
```

#### 3.2.4 已实现工具：best_seller（Shopify GraphQL GMV 排行）

> **当前状态：** best_seller 使用 Shopify GraphQL 查询近 30 天订单 GMV 数据，按销售额排序。不再使用 ES "best seller" 关键词搜索。当订单数据稀疏时，回退到最近创建的商品。

```python
@function_tool
async def best_seller(
    context: RunContextWrapper[AgentContext],
    category: str | None = None,
    limit: int = 5,
) -> str:
    """Get the best-selling products in the store.

    Uses real sales data (GMV from the last 30 days) to rank products.
    Falls back to recently created products if sales data is sparse.

    Args:
        category: Optional category to filter best sellers.
        limit: Number of products to return (default 5).
    """
    client = await get_shopify_client_async(context.context.shop_name)
    product_ids = await client.get_top_selling_product_ids(limit=limit * 2)
    products = await client.get_products_by_ids(product_ids)
    # ... filter by category and format results
```

#### 3.2.5 新开发工具：遵循统一模式（Phase 2+ 示例）

```python
@function_tool
async def order_query(
    context: RunContextWrapper[AgentContext],
    order_id: str | None = None,
    email: str | None = None,
) -> str:
    """Query order status from Shopify.

    Args:
        order_id: Shopify order ID
        email: Customer email (alternative lookup)
    """
    shopify_client = get_shopify_client(context.context.shop_name)
    order = await shopify_client.get_order(order_id=order_id, email=email)
    return format_order_result(order)
```

### 3.3 Sensitive Tool Guardrails

- **checkout**: 生成 Storefront Cart checkoutUrl，无需服务端 HITL（用户在 Shopify 侧确认支付）
- **return_tool**: `needs_approval=True` — requires confirmation before initiating return
- **sales_query**: Output guardrail — must not expose raw sales numbers; only relative statements ("one of our best-sellers")

---

## 4. Knowledge Architecture (RAG)

### 4.1 复用策略：从 sales_agent 项目继承已有工具

本项目（openai_agents）的产品搜索和知识库搜索**复用** `/path/to/your/repos/sales_agent` 项目已实现的模块，而非重新开发。需要复用的核心模块：

| 复用模块 | 源文件 | 核心能力 | 新项目中的用途 |
|----------|--------|----------|---------------|
| **ProductSearchClient** | `src/product_search_client.py` | ES 商品搜索：BM25 / Hybrid(knn+BM25) / Hybrid+Rerank 三模式，支持双语搜索 | → `product_search` 工具 |
| **FAQ ES Manager** | `src/es/faq_es_manager.py` | FAQ 索引管理 | → `faq_search` 工具 |

### 4.2 Knowledge Sources & Processing Pipeline

```
┌──────────────────┐     ┌──────────────┐     ┌──────────────┐
│  Merchant Upload │────▶│ file_parse_  │────▶│ KnowledgeBase│
│  (PDF, DOC, URL) │     │ and_split    │     │ Manager      │
│                  │     │ (外部服务)    │     │ → ES Index   │
└──────────────────┘     └──────────────┘     │ (child_chunk │
                                               │  + embedding)│
┌──────────────────┐     ┌──────────────┐     └──────┬───────┘
│  Shopify Product │────▶│ ProductIndex │────▶        │
│  API Data        │     │ Manager      │             │
│  (title, variants│     │ (searchable_ │             │
│   tags, etc.)    │     │  text 富化)   │             │
└──────────────────┘     └──────────────┘             │
                                                       ▼
                                              ┌──────────────┐
                                              │  RAG Query   │
                                              │  policy_query│
                                              │  / faq_search│
                                              └──────────────┘
```

**与原架构设计的关键变更：**
- 删除了"Shopify Web Scraping"来源——商品信息通过 Shopify Product API 直接获取并由 ProductIndexManager 入 ES 索引
- 文档处理使用已有的 `file_parse_and_split` 外部服务（parent/child chunk 切分），KnowledgeBaseManager 直接消费其输出

### 4.3 RAG Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Embedding model | **BAAI/bge-large-zh-v1.5** (SiliconFlow API) | 已在 sales_agent 中验证，1024维，中英文均表现良好 |
| Chunking strategy | **Parent/Child chunk**（由 file_parse_and_split 服务完成） | 已有实现：parent_chunk (~3000字符) 提供上下文，child_chunk (~200字符) 用于精准匹配 |
| Search engine | **Elasticsearch** (已有集群) | sales_agent 已在用，无需引入新组件；原生支持 knn + BM25 混合检索 |
| Retrieval strategy | **Hybrid: BM25 + knn vector + Rerank** (ES 顶层 knn + BM25 should 融合) | 已验证的架构：BM25 miss 时不影响向量召回（不设 minimum_should_match） |
| Reranking | **BAAI/bge-reranker-v2-m3** (SiliconFlow API) | 已在 sales_agent 中验证，中英文均表现良好 |
| 双语检索 | **Bilingual search**（自动检测查询语言，非英文翻译为英文再检索一路，合并去重） | 已实现，跨语种召回显著提升 |

**为什么不再使用原设计中的 pgvector/Pinecone + text-embedding-004 + Cohere rerank：**
1. sales_agent 项目已在生产环境验证了 ES + SiliconFlow embedding/rerank 方案
2. ES 原生 knn 检索 + BM25 融合比 pgvector 更成熟
3. 复用已有基础设施（ES 集群、SiliconFlow API key、索引 schema）可大幅减少开发和运维成本

### 4.4 RAG Query Flow

**商品搜索（复用 ProductSearchClient）：**

```
User Query → Language Detection
  ├─ English → Single-language search
  │             ├─ BM25 only (if hybrid disabled)
  │             ├─ Hybrid (knn + BM25) (if hybrid enabled)
  │             └─ Hybrid + Rerank (if both enabled)
  └─ Non-English → Bilingual search
                   ├─ Route 1: Original query → Hybrid search
                   ├─ Route 2: LLM translate → EN → Hybrid search
                   └─ Merge & deduplicate by product_id
```

**知识库搜索（复用 KnowledgeBaseManager）：**

```
User Question → Embedding (SiliconFlow bge-large-zh-v1.5)
  → Language Detection
  ├─ English → Single hybrid_search (knn + BM25, no minimum_should_match)
  └─ Non-English → Bilingual hybrid_search
                   ├─ Route 1: Original query embedding → hybrid_search
                   ├─ Route 2: LLM translate → embed → hybrid_search
                   └─ Cross-path dedup by (parent_index, file_name), keep higher score
  → (Optional) Rerank by bge-reranker-v2-m3
  → Top-K chunks → LLM Synthesis → Answer
```

### 4.5 复用集成方式

新项目通过 Python 包引用或代码复制的方式复用上述模块。集成要点：

1. **ProductSearchClient** 封装为 `@function_tool`：
   - 保留原有的 `search()` 方法签名（shop_name, query, color, size, price_min, price_max, limit, sort_by）
   - 返回格式与原项目一致（`{found, products, total_count, message}`）
   - 双语搜索、混合检索、Rerank 能力全部保留

2. **KnowledgeBaseManager** 封装为 `@function_tool`：
   - 保留 `hybrid_search()` / `bilingual_hybrid_search()` 方法
   - 文档上传接口复用 `insert_from_file_parse_response()` 方法
   - policy_query 工具内部调用 hybrid_search，将返回的 chunks 交给 LLM 综合回答

3. **Embedding & Rerank 客户端**：直接复用 `SiliconFlowEmbeddingClient` 和 `RerankClient`，注入到 ProductSearchClient 和 KnowledgeBaseManager

4. **ES 索引 schema**：沿用 `shop_{shop_name}_products_index` 和 `shop_{shop_name}_knowledge_index` 的 mapping 定义

---

## 5. Session & Memory Architecture

### 5.1 Session Layers

| Layer | Scope | Storage | SDK Mechanism |
|-------|-------|---------|---------------|
| **Conversation Memory** | Single conversation (multi-turn) | `SQLiteSession` (本地 SQLite) | SDK built-in `Session` |
| **User Profile** | Cross-conversation (long-term) | Internal User DB | Context + `update_user_profile` tool (Phase 3) |
| **Agent Context** | Single conversation | `AgentContext` (内存) | SDK `RunContextWrapper` |
| **Behavioral Events** | Cross-conversation (analytics) | Event DB / Data warehouse | Hook-based collection (Phase 4) |

> **Phase 1 现状：** 使用 SDK 提供的 `SQLiteSession` 进行会话持久化（`sessions.db`），而非 Redis。Redis 计划在生产部署时引入。

### 5.2 Session Flow

```python
# Per-conversation session management (Phase 1: SQLite)
from agents.memory import SQLiteSession

session = SQLiteSession(session_id=session_id, db_path="sessions.db")

# Each turn
result = Runner.run_streamed(
    current_agent,
    input_items,
    context=shared_context,
    session=session,
    run_config=run_config,
)

current_agent = result.last_agent
```

### 5.3 User Profile Strategy

```
┌─────────────────────────────────────────────────────┐
│                   User Profile                      │
├─────────────┬──────────────┬───────────────────────┤
│ Demographics │ Preferences  │ Behavioral Signals    │
│ - name       │ - style      │ - browsing categories │
│ - region     │ - budget     │ - click-through rate  │
│ - language   │ - colors     │ - purchase frequency  │
│              │ - categories │ - avg order value     │
└─────────────┴──────────────┴───────────────────────┘
         ▲                           │
         │    update_user_profile     │
         └───────────────────────────┘
```

User profile is loaded into `AgentContext.user_profile` at conversation start and updated via the `update_user_profile` tool during conversation. This enables:

- Dynamic instructions: Inject user profile into agent prompts
- Personalized recommendations: Use profile for filtering/sorting
- Cross-session continuity: User preferences persist across conversations

---

## 6. Guardrail Design

> **当前状态：✅ 已实现** — Phase 2 完成。2 个 input guardrail + 3 个 output guardrail + PII 预处理 (redact_pii)。

### 6.1 Input Guardrails

| Guardrail | Scope | Behavior | 实现方式 |
|-----------|-------|----------|----------|
| **Prompt Injection Detection** | Both agents (first turn only) | Block if injection pattern detected (`tripwire_triggered=True`) | `run_in_parallel=False`, regex patterns for "ignore previous instructions", "jailbreak", etc. |
| **PII Detection** | Both agents | Log warning but don't block (`tripwire_triggered=False`) | Regex patterns for credit card, SSN; does NOT redact email (normal input) |

**PII 预处理（非 guardrail）：** `redact_pii()` 在消息发送给 LLM 之前预处理，替换信用卡号和 SSN 为 `[REDACTED]`。这不是 SDK guardrail，而是 app.py 中的文本预处理步骤。

### 6.2 Output Guardrails

| Guardrail | Scope | Behavior | 实现方式 |
|-----------|-------|----------|----------|
| **No Sensitive Data Leakage** | Both agents | Block if API tokens/merchant secrets detected in output (`tripwire_triggered=True`) | Regex patterns for `X-Shopify-Access-Token`, `shpat_*`, `shpca_*` |
| **No Hallucinated Policies** | ServiceAgent | Block if multiple fabricated policy claims detected | Regex for specific claims like "30-day return" that weren't sourced from policy_query |
| **No Raw Sales Numbers** | SalesAgent | Block if raw numeric sales data detected (`tripwire_triggered=True`) | Regex patterns for "sold N units" style assertions; registered on SalesAgent output guardrails |

### 6.3 Tool Guardrails

| Guardrail | Tool | Behavior |
|-----------|------|----------|
| **Cart limit check** | add_to_cart | Reject if cart exceeds store limits |
| **Return eligibility** | return_tool | Check policy before allowing return action |

---

## 7. Streaming & Frontend Integration

### 7.1 Streaming Architecture

```python
result = Runner.run_streamed(
    current_agent,
    input_items,
    context=shared_context,
    session=session,
    run_config=run_config,
)

async for event in result.stream_events():
    if isinstance(event, RawResponsesStreamEvent):
        # Token-by-token text from LLM response
        if hasattr(event.data, "delta") and hasattr(event.data.delta, "content"):
            for content_part in event.data.delta.content or []:
                if hasattr(content_part, "text") and content_part.text:
                    yield sse_event("text", {"token": content_part.text})

    elif isinstance(event, RunItemStreamEvent):
        if isinstance(event.item, MessageOutputItem):
            # Complete message from agent
            text = ItemHelpers.text_message_output(event.item)
            cards = _extract_product_cards(text, context)
            clean_text = _strip_product_ids(text)
            yield sse_event("message", {"agent": event.item.agent.name, "text": clean_text})
            if cards:
                yield sse_event("product_cards", {"cards": cards})

        elif isinstance(event.item, ToolCallItem):
            yield sse_event("tool_call", {"tool": name, "status": "calling"})

        elif isinstance(event.item, ToolCallOutputItem):
            yield sse_event("tool_result", {"output": str(event.item.output)[:500]})

        elif isinstance(event.item, HandoffOutputItem):
            yield sse_event("handoff", {
                "from": event.item.source_agent.name,
                "to": event.item.target_agent.name,
            })
```

### 7.2 SSE Event Types

**当前实现的 SSE 事件类型（15 种）：**

| Type | Description | Example |
|------|-------------|---------|
| **text** | Streaming LLM token | `{"token": "Hello"}` |
| **message** | Complete agent message | `{"agent": "SalesAgent", "text": "Here are some options..."}` |
| **tool_call** | Tool invocation notification | `{"tool": "product_search", "status": "calling"}` |
| **tool_result** | Tool output (truncated) | `{"output": "Found 5 products..."}` |
| **product_cards** | Structured product card data | `{"cards": [{product_id, title, variants, ...}]}` |
| **discount_card** | Discount/promotion card data | `{"discounts": [{title, discount_type, ...}]}` |
| **review_card** | Product review card data | `{"reviews": [{product_id, rating, ...}]}` |
| **bundle_card** | Bundle deal card data | `{"bundles": [{title, discount_type, ...}]}` |
| **variant_selector** | Variant selection UI (color/size picker) | `{"product_id": "...", "colors": [...], "variants": [...]}` |
| **checkout_card** | Checkout URL | `{"discount_code": "X", "checkout_url": "https://..."}` |
| **handoff** | Agent switch notification | `{"from": "SalesAgent", "to": "ServiceAgent"}` |
| **human_handoff** | Transfer to human agent request | `{"session_id": "...", "reason": "..."}` |
| **approval_required** | HITL tool approval required | `{"approval_id": "...", "tool": "return_tool"}` |
| **error** | Stream error | `{"message": "..."}` |
| **done** | Stream complete (may include `paused` for HITL) | `{}` or `{"paused": true, "approval_id": "..."}` |

### 7.3 Structured Output for UI Cards

> 字段与 sales_agent 项目 `ProductSearchClient._format_response` 返回结构对齐，确保前端无需适配。

**当前实现：** 使用 dict 而非 Pydantic Model，通过 `_product_to_card()` 函数转换。产品卡片数据存储在 `context.ui_products` 中，SSE streaming 层提取并发射 `product_cards` 事件后清空。

```python
def _product_to_card(p: dict) -> dict:
    """Convert a raw ES product hit to the ProductCard dict schema."""
    variants = []
    for v in p.get("variants", []):
        variants.append({
            "variant_id": v.get("variant_id") or v.get("id"),
            "title": v.get("title"),
            "price": v.get("price"),
            "sku": v.get("sku"),
            "inventoryQuantity": v.get("inventoryQuantity", 0),
            "in_stock": v.get("in_stock", False),
        })

    return {
        "product_id": p.get("product_id", ""),
        "title": p.get("title", ""),
        "currency": p.get("currency", "USD"),
        "image_url": p.get("image_url"),
        "vendor": p.get("vendor"),
        "handle": p.get("handle"),
        "product_type": p.get("product_type"),
        "description": p.get("description"),
        "variants": variants,
        "variant_colors": p.get("variant_colors", []),
        "variant_sizes": p.get("variant_sizes", []),
    }
```

> **与原始设计的差异：** 实际实现使用 dict 而非 Pydantic `ProductCard`/`Variant` model，并增加了 `product_type` 和 `description` 字段供前端渲染。`ui_products` 采用增量合并（`merge_ui_products()`），而非每轮清空，以支持跨 turn 的产品卡片积累，cap at 50 条防止无限增长。

---

## 8. Observability & Monitoring

> **当前状态：✅ 已实现** — Phase 4 partial。SDK 内建 tracing 已配置：`LoggingTraceProcessor`（Python logger + 可选 JSONL 文件）、`trace()` 上下文包裹 agent runs、`custom_span` 记录 intent routing、`trace_metrics.py` 提取 JSONL 聚合指标。

### 8.1 Tracing (SDK Built-in)

```python
with trace("Sales Chatbot", group_id=conversation_id, metadata={"shop": shop_name}):
    result = Runner.run_streamed(current_agent, input_items, context=context, session=session, run_config=run_config)
```

Every agent run automatically captures:
- Agent executions, LLM calls, tool calls, handoffs, guardrail checks
- Token usage per agent
- Latency breakdown

### 8.2 Custom Metrics

| Metric | Purpose |
|--------|---------|
| Intent router accuracy | Validate routing quality |
| Handoff frequency | Should be very low in 2-agent design; high frequency indicates router issues |
| Tool call success rate | Monitor API health |
| Recommendation click-through rate | Measure recommendation quality |
| Cart abandonment rate | Identify purchase flow friction |
| Guardrail trigger rate | Monitor safety boundary effectiveness |
| End-to-end conversation latency | User experience |
| SalesAgent stage distribution | Understand where users drop off in the shopping flow |

### 8.3 Trace Processors

```python
# Export traces to external observability platforms
add_trace_processor(LangfuseProcessor())  # or Datadog, LangSmith, etc.
```

---

## 9. Deployment Architecture

### 9.1 Service Topology

**当前实现（Phase 1）：**

```
┌─────────────┐     ┌──────────────────┐     ┌──────────────┐
│  Frontend    │────▶│  Agent Service   │────▶│  Shopify API │
│  (Chat UI)   │◀────│  (FastAPI)       │     └──────────────┘
└─────────────┘     │                  │     ┌──────────────┐
                     │  - Intent Router │     │  ES Cluster  │
                     │  - Runner        │────▶│  (Products)  │
                     │  - Sessions      │     └──────────────┘
                     │  - Context Mgmt  │
                     └──────────────────┘
                              │
                              ▼
                     ┌──────────────┐
                     │  SQLite      │
                     │  (Sessions)  │
                     └──────────────┘
```

**目标架构（Phase 2+）：**

```
┌─────────────┐     ┌──────────────────┐     ┌──────────────┐
│  Frontend    │────▶│  Agent Service   │────▶│  Shopify API │
│  (Chat UI)   │◀────│  (FastAPI)       │     └──────────────┘
└─────────────┘     │                  │     ┌──────────────┐
                     │  - Intent Router │     │  ES Cluster  │
                     │  - Runner        │────▶│  (Products + │
                     │  - Sessions      │     │   Knowledge) │
                     │  - Context Mgmt  │     └──────────────┘
                     │                  │     ┌──────────────┐
                     │                  │────▶│  User DB     │
                     └──────────────────┘     │  (Profiles)  │
                              │               └──────────────┘
                              ▼
                     ┌──────────────┐
                     │  Redis       │
                     │  (Sessions,  │
                     │   Cache)     │
                     └──────────────┘
```

### 9.2 API Endpoints

**已实现（Phase 1）：**

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/chat` | POST | Send message, receive streaming SSE response |
| `/chat/{session_id}/history` | GET | Get conversation history（Phase 1 返回空列表） |
| `/health` | GET | Health check |

**计划实现（Phase 2+）：**

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/webhook/shopify` | POST | Receive Shopify webhooks (order updates, etc.) |
| `/admin/knowledge/upload` | POST | Upload merchant knowledge documents |

**当前 ChatRequest schema：**

```python
class ChatRequest(BaseModel):
    message: str
    session_id: str
    shop_name: str  # 必填，多租户标识
    customer_id: str | None = None
    customer_email: str | None = None
    language: str = "en"
```

### 9.3 Request Flow

```
1. POST /chat {"message": "I want a red dress", "session_id": "abc", "shop_name": "my-store"}
2. Intent Router classifies: intent=shopping (仅首轮执行)
3. Load/create AgentContext, set initial_intent
4. Determine starting agent based on intent (SalesAgent or ServiceAgent)
5. Create SQLiteSession for session_id
6. Runner.run_streamed(current_agent, input_items, context, session, run_config)
7. Stream events back to frontend via SSE
8. After run completes, update current_agent if handoff occurred
```

### 9.4 Scaling Considerations

- **Stateless Agent Service**: Each request carries session_id; state stored in SQLite (Phase 1) / Redis (production)
- **Session affinity**: Not required — session storage allows any instance to serve any conversation
- **Rate limiting**: Per-shop rate limiting on Shopify API calls
- **Cost control**: All components use gemini/gemini-3.5-flash via LiteLLM for cost efficiency

---

## 10. Model Strategy

| Component | Model | Rationale |
|-----------|-------|-----------|
| Intent Router | Regex + keyword matching | Zero-cost, <5ms latency; unmatched defaults to SalesAgent, handoff corrects mis-routes |
| SalesAgent | gemini/gemini-3.5-flash via LiteLLM | Complex multi-turn orchestration, 3 tools + 1 as_tool + 1 handoff, handles everything from greeting to cart |
| ServiceAgent | gemini/gemini-3.5-flash via LiteLLM | Emotion handling + 6 tools + 1 as_tool + 1 handoff, needs nuance |
| Embedding (复用) | BAAI/bge-large-zh-v1.5 (SiliconFlow API) | 中英文均表现良好，1024维，已在 sales_agent 生产验证 |
| Rerank (复用) | BAAI/bge-reranker-v2-m3 (SiliconFlow API) | 中英文均表现良好，已在 sales_agent 生产验证 |

---

## 11. Implementation Priority (Phased)

### Phase 1: MVP (Core Shopping Flow) ✅ 已完成

- Intent Router: regex-only（未命中默认 shopping，误路由由 Agent handoff 纠正）
- SalesAgent with: **product_search (复用)**, best_seller (复用 ProductSearchClient), add_to_cart (mock)
- **集成复用模块：ProductSearchClient + SiliconFlowEmbeddingClient + RerankClient**（从 sales_agent 项目引入）
- Session management: SQLiteSession（本地 SQLite）
- SSE streaming to frontend (text, message, tool_call, tool_result, product_cards, handoff, done)
- AgentContext with shopping state + ui_products
- /chat, /chat/{session_id}/history, /health API endpoints

### Phase 2: Service + Knowledge ✅ 已完成

- ServiceAgent with: order_query, shipping_query, return_query, **policy_query (Shopify REST)**, **faq_search (复用 FAQ ES Manager)**, return_tool
- **集成复用模块：FAQElasticsearchManager**（从 sales_agent 项目引入）
- **ShopifyClient**：直接 REST/GraphQL API 调用（aiohttp），参考 Go 实现
- Handoffs between SalesAgent ↔ ServiceAgent (Agent-as-Tool dual pattern)
- Input guardrails (prompt injection, PII detection + redaction)
- Output guardrails (no sensitive data leak, no hallucinated policies, no raw sales numbers)
- Session tracking per agent (current_agent updated after handoff)

### Phase 3A: Core Shopping Features ✅ 已完成

- SalesAgent adds: **discount_query** (复用 ShopifyClient.get_discounts), **checkout** (HITL + Storefront Cart, requires add_to_cart first), **update_user_profile** (SQLite-backed UserProfileStore)
- **Human-in-the-loop**: checkout + return_tool both use `needs_approval=True`，SSE `approval_required` 事件 + `/chat/approve` 端点
- **User profile system**: SQLite 持久化 + 跨会话加载
- **SalesAgent COMPARE and RECOMMEND stages**: 增强 instructions
- **/webhook/shopify**: HMAC 验证 + orders/create → 用户画像更新
- **SSE 新事件类型**: `approval_required`, `discount_card`

### Phase 3B: Extended Shopping Features ✅ 已完成（stubs）

- SalesAgent adds: bundle_query (stub)
- /admin/knowledge/upload endpoint ✅ 已实现

### Phase 3C: Deferred

- sales_query (Shopify Analytics 受限; best_seller 已提供相对热度信号)

### Phase 4: Intelligence & Optimization

- Cart abandonment nudges (server-side timer)
- A/B testing for recommendation strategies
- Observability dashboard
- Full guardrails (prompt injection, PII)

---

## 12. Key Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| Shopify API rate limits | Implement request queuing and caching; use webhooks for real-time updates |
| LLM hallucination for policy answers | RAG with strict no-answer fallback; output guardrails; KnowledgeBaseManager hybrid_search 已验证召回率 |
| SalesAgent prompt too complex | Structured "routines" in instructions; monitor stage distribution to simplify |
| High token cost for long conversations | Use `handoff_input_filter` to trim history on handoff; `max_turns` to cap conversation length |
| Agent routing errors (wrong intent) | Confidence threshold in router; if < 0.7, default to SalesAgent; SalesAgent can hand off to ServiceAgent if needed |
| Sensitive data exposure | PII input guardrail; no-raw-numbers output guardrail; `trace_include_sensitive_data=False` |
| Cart abandonment detection timing | Server-side timer (not LLM-driven); fixed-template messages per PRD |
| SalesAgent tool overload (8 tools) | Monitor tool selection accuracy; if issues, use `tool_search` to defer loading |
| Low-confidence routing to wrong agent | Default to SalesAgent on low confidence; SalesAgent's GREETING stage naturally redirects via handoff if needed |
