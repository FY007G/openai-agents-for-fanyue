# Refactor: add_to_cart & checkout from HITL to Local Tools

## Context

Current architecture uses HITL (Human-in-the-Loop) for `add_to_cart` and `checkout`: AI calls tool → SDK pauses → frontend executes Shopify API → `/chat/approve` resumes run. This blocks the conversation, adds complexity (RunState serialization, approval TTL, multi-step resume), and makes multi-add-to-cart scenarios fragile.

New approach: `add_to_cart` and `checkout` become **local tools** (`needs_approval=False`). They no longer call Shopify API — instead they store intent data on `AgentContext`, which SSE layer emits as events. Frontend executes Shopify API independently and writes results back via a new `POST /chat/sync-cart` endpoint. Frontend then sends a simulated user message to continue the conversation.

## Changes by File

### 1. `src/agents/context.py` — Add new UI payload fields, remove HITL-only fields

**Add:**
- `ui_add_to_cart: list[dict[str, Any]] = Field(default_factory=list)` — intent data list for add_to_cart SSE events (list 而非单 dict，支持同一次 run 多次调用)
- `ui_checkout: dict[str, Any] | None = None` — intent data for checkout SSE event

**Remove (no longer needed without HITL resume):**
- `pending_cart_result: dict[str, Any] | None = None`
- `pending_checkout_result: dict[str, Any] | None = None`

**Remove (no longer needed — variant selection is now handled by add_to_cart event):**
- `ui_variant_selector: dict[str, Any] | None = None` — 变体选择数据改由 `add_to_cart` 事件的 `selected_variant_id` 字段触发，`product_cards` 事件已包含完整 variants 数据，前端可自行派生颜色/尺寸选项，不再需要独立的 `variant_selector` 事件

**Keep unchanged:**
- `cart_id`, `cart_items`, `current_variant_id` — still needed by `/chat/sync-cart` to write back and by checkout to reference
- `pending_checkout` — repurpose as `ui_checkout` (see below)

### 2. `src/tools/add_to_cart.py` — Local tool, no Shopify API call

Change `@function_tool(needs_approval=True)` → `@function_tool(needs_approval=False)`.

Replace body: append intent 到 `ctx.ui_add_to_cart` list（而非覆盖，支持同一次 run 多次调用）。不构建商品卡数据——商品卡由 SSE 层通过独立的 `product_cards` 事件发射，与搜索结果展示复用同一事件类型和渲染组件。

```python
@function_tool(needs_approval=False)
async def add_to_cart(context, product_id, variant_id=None, quantity=1):
    ctx = context.context
    # 追加意图到 list（支持多次调用）
    ctx.ui_add_to_cart.append({
        "product_id": product_id,          # GID，供 SSE 层查找商品卡 + 前端 fallback
        "selected_variant_id": variant_id,  # null = 多变体，需要前端选择
        "quantity": quantity,
    })
    if variant_id:
        return "Add-to-cart intent recorded (single variant). Reply: 好的，我帮您把该商品加入购物车。"
    else:
        return "Add-to-cart intent recorded (multiple variants). Reply: 好的，请在商品卡选择想要的变体并确认。"
```

Remove `_do_add_to_cart` entirely (no Shopify client import needed).

**Tool 入参（保持不变）：**
- `product_id: str` — 必填，Shopify Product GID
- `variant_id: str | None` — 用户已选定变体时传入，None 表示多变体需前端选择
- `quantity: int` — 数量，默认 1

### 3. `src/tools/product_search.py` — Remove `ui_variant_selector` construction

Remove the code block that builds `ui_variant_selector` (lines 93-114). This code iterates products to find the first multi-variant one and builds a selector payload with colors/sizes/variants. This is no longer needed — the `add_to_cart` event now triggers variant selection at the right time (when user decides to add to cart), and the `product_cards` event already contains full variant data that the frontend can use to render a selector.

### 4. `src/tools/checkout.py` — Local tool, no Shopify API call

Change `@function_tool(needs_approval=True)` → `@function_tool(needs_approval=False)`.

Replace body: write intent data to `ctx.ui_checkout` and return a prompt.

```python
@function_tool(needs_approval=False)
async def checkout(context, discount_code=None):
    ctx = context.context
    if not ctx.cart_id:
        return "No shopping cart found. Please add items to the cart first."
    ctx.ui_checkout = {
        "discount_code": discount_code,
    }
    return "Checkout intent recorded. Reply: 好的，正在为您准备结算。"
```

Remove `_do_checkout` entirely.

**Tool 入参：**
- `discount_code: str | None` — 可选折扣码

**Tool 返回值：**
- 有 cart_id：返回提示文案 + 在 context 上存储 `ui_checkout`
- 无 cart_id：返回错误提示

### 5. `src/api/streaming.py` — Emit `product_cards` + `add_to_cart` and `checkout` SSE events

**核心设计原则**：商品卡渲染和加购意图信号**分离为两个独立事件**——

- `product_cards` 事件：负责渲染，复用现有事件类型和前端组件（与搜索结果展示完全一致）
- `add_to_cart` 事件：纯意图信号，只携带 `product_id` + `selected_variant_id` + `quantity`，前端据此决定哪个商品卡需要展示加购 UI（变体选择器 / 确认按钮）

分离的好处：
1. **单一职责**——`product_cards` 只管渲染，`add_to_cart` 只管意图
2. **前端复用**——商品卡组件无需区分"搜索展示"和"加购展示"，加购 UI 通过 `add_to_cart` 信号叠加
3. **容错**——即使 `product_cards` 中的商品卡因 session 历史截断而缺失，`add_to_cart` 信号自带 `product_id`，前端可自行 fallback 查询
4. **多次加购**——`ui_add_to_cart` 为 list，SSE 层遍历逐个发射 `product_cards` + `add_to_cart` 对，不会覆盖

**UI payload 发射位置**：所有 `ui_*` 字段的 SSE 事件发射统一放在 `ToolCallOutputItem` 分支内，而非每次 stream event 迭代末尾检查。

原因：`ui_*` 数据由 tool 函数执行时写入 context，tool 执行完成后的第一个 stream event 就是 `ToolCallOutputItem`。在 text delta / MessageOutputItem 上检查是无效的，且在循环末尾无条件检查会在每次迭代（包括不相关的 text delta）上做无用功。移入 `ToolCallOutputItem` 分支后，发射时机精确——每个 tool 执行完立即发射对应的 UI 事件，多 tool 交叉场景也不会漏或重复。

同时重构现有的 `ui_discounts` / `ui_reviews` / `ui_bundles` 发射逻辑，一并移入 `ToolCallOutputItem` 分支。`pending_checkout` / `ui_variant_selector` 的发射则直接删除（见下方 Remove 部分）。

```python
# 在 ToolCallOutputItem 分支内：
elif isinstance(event.item, ToolCallOutputItem):
    output_str = str(event.item.output)
    logger.info("[ToolResult] output: %s", _truncate(output_str, 1000))
    yield sse_event("tool_result", {"output": output_str[:500]})

    # ── UI payload 发射：tool 刚执行完，此时数据一定已在 context 上 ──

    # ui_discounts
    if context and hasattr(context, "ui_discounts") and context.ui_discounts:
        yield sse_event("discount_card", {"discounts": context.ui_discounts})
        context.ui_discounts = []

    # ui_reviews
    if context and hasattr(context, "ui_reviews") and context.ui_reviews:
        yield sse_event("review_card", {"reviews": context.ui_reviews})
        context.ui_reviews = []

    # ui_bundles
    if context and hasattr(context, "ui_bundles") and context.ui_bundles:
        yield sse_event("bundle_card", {"bundles": context.ui_bundles})
        context.ui_bundles = []

    # ui_add_to_cart: 每个 intent 发射一对事件 —— add_to_cart(意图) 先，product_cards(渲染) 后
    # 顺序原因：add_to_cart 是主信号，前端先存为 pending state；
    # product_cards 到达时一次性渲染带加购 UI 的商品卡，避免先渲染纯卡再打补丁导致闪烁。
    # 若 product_cards 缺失（card 提取失败），前端已有 intent 可主动 fallback 查询。
    if context and hasattr(context, "ui_add_to_cart") and context.ui_add_to_cart:
        for intent in context.ui_add_to_cart:
            product_id = intent.get("product_id", "")
            # 先发意图信号，前端据此准备加购 UI state
            yield sse_event("add_to_cart", {
                "product_id": product_id,
                "selected_variant_id": intent.get("selected_variant_id"),
                "quantity": intent.get("quantity", 1),
            })
            # 再发渲染数据，前端合并 pending intent 一次性渲染
            card = await extract_product_card_by_id(product_id, session) if session and product_id else None
            if card:
                yield sse_event("product_cards", {"cards": [card]})
        context.ui_add_to_cart = []

    # ui_checkout event (纯信号 + discount_code，不含 cart_id/cart_items——前端自己管理 cart 状态)
    if context and hasattr(context, "ui_checkout") and context.ui_checkout:
        yield sse_event("checkout", context.ui_checkout)
        context.ui_checkout = None
```

**多 tool 交叉场景验证**：同一 response 中 AI 连续调用两次 `add_to_cart`——
1. `ToolCallItem(add_to_cart_1)` → 无 UI 数据
2. SDK 执行 `add_to_cart_1`，`ui_add_to_cart` 追加一条
3. `ToolCallOutputItem(add_to_cart_1)` → 检查，发射 product_cards + add_to_cart，清空
4. `ToolCallItem(add_to_cart_2)` → `ui_add_to_cart` 已清空，无 UI 数据
5. SDK 执行 `add_to_cart_2`，`ui_add_to_cart` 追加一条
6. `ToolCallOutputItem(add_to_cart_2)` → 检查，发射第二组事件，清空

每次 add_to_cart intent 在自己的 tool 执行完成后立即发射，互不干扰。

前端收到的 **`product_cards` 事件**（复用现有格式，无需新增字段）：

```json
{
  "cards": [{ "product_id": "gid://...", "title": "...", "variants": [...], ... }]
}
```

前端收到的 **`add_to_cart` 事件**（纯意图信号，无渲染数据）：

```json
{
  "product_id": "gid://shopify/Product/123",
  "selected_variant_id": "gid://shopify/ProductVariant/456" | null,
  "quantity": 1
}
```

前端通过 `product_id` 关联两个事件：`add_to_cart.product_id` 对应 `product_cards.cards[].product_id`，在该商品卡上叠加变体选择器 / 加购确认按钮。

前端收到的 `checkout` 事件结构：

```json
{
  "discount_code": "SUMMER20" | null
}
```

注意：不传 `cart_id` 和 `cart_items`——前端自己管理 cart 状态，收到信号后调 `cartQuery` 获取最新 cart，避免后端回传冗余或过时数据。`ctx.cart_id` 在后端仅用于 checkout tool 的"有无购物车"校验。

**Remove from `stream_to_sse()`:**
- The per-iteration UI payload check block (lines 196-219): the `ui_discounts`/`ui_reviews`/`ui_bundles`/`pending_checkout`/`ui_variant_selector` checks that run at the end of **every** stream event iteration. These are replaced by the `ToolCallOutputItem`-scoped emission above. Moving here also fixes the existing `ui_discounts`/`ui_reviews`/`ui_bundles` patterns — they follow the same principle (written by tool, consumed after tool output) but were previously checked on every iteration unnecessarily.

**Keep unchanged:**
- `extract_product_card_by_id()` — add_to_cart 对应的 product_cards 事件复用此函数从 session 历史构建商品卡

### 6. `src/api/app.py` — Remove HITL path, add `/chat/sync-cart` endpoint

**Simplify `/chat` HITL interruption handling:**
- Keep the `if result.interruptions:` block — `return_tool` still uses HITL and needs it
- Remove the add_to_cart/checkout-specific branches inside it (lines 464-497): the `if tool == "add_to_cart":` product_cards emission and the `elif tool == "checkout":` checkout_summary emission
- The generic interruption infrastructure (approval_id, RunState serialization, `approval_required` event emission) stays intact for `return_tool`

**Simplify `/chat/approve`:**
- Remove the add_to_cart/checkout-specific branches (lines 565-614): the `if tool_name == "add_to_cart"` / `elif tool_name == "checkout"` logic that pre-stores `pending_cart_result`/`pending_checkout_result` on context
- The approve endpoint's core flow (RunState deserialize → approve/reject → resume) stays intact for `return_tool`
- The multi-interruption check at the end (lines 649-711) — remove add_to_cart/checkout branches; keep generic infrastructure

**Add new endpoint:**

```python
class CartSyncRequest(BaseModel):
    session_id: str
    shop_name: str
    cart_id: str
    cart_items: list[dict[str, Any]]
    variant_id: str | None = None  # for single-variant add_to_cart

@app.post("/chat/sync-cart")
async def sync_cart(req: CartSyncRequest):
    """Frontend calls this after executing Shopify Cart API to write results
    back to session context. Does NOT resume an agent run — just persists state."""
    session_data = await _load_session(req.shop_name, req.session_id)
    if not session_data:
        return {"error": "Session not found"}
    ctx, agent_name = session_data
    ctx.cart_id = req.cart_id
    ctx.cart_items = req.cart_items
    if req.variant_id:
        ctx.current_variant_id = req.variant_id
    await _save_session(req.shop_name, req.session_id, ctx, agent_name)
    return {"status": "ok"}
```

### 7. `src/api/schemas.py` — Add CartSyncRequest

Add the new schema. Remove `ApprovalRequest.tool_output` field's add_to_cart/checkout-specific documentation (though the schema itself stays since `return_tool` still uses HITL).

### 8. `src/agents/sales_agent.py` — Update PURCHASE routine instructions

Update the `PURCHASE Routine` section to reflect the new flow:

- `add_to_cart` no longer requires approval — just call it
- After add_to_cart, the AI should say the appropriate text and wait
- When user says "I've added to cart", call `checkout` to trigger the checkout event
- `checkout` no longer requires approval — just call it

### 9. `tests/test_integration.py` — Rewrite add_to_cart/checkout tests

**Remove:**
- `test_add_to_cart_creates_cart` — no longer creates Shopify cart
- `test_checkout_generates_permalink` — no longer calls Shopify API

**Add:**
- `test_add_to_cart_stores_intent_with_variant` — verify `ctx.ui_add_to_cart` = `[{product_id: "gid://...", selected_variant_id: "gid://...", quantity: 1}]`
- `test_add_to_cart_stores_intent_no_variant` — verify `selected_variant_id` is None
- `test_checkout_stores_intent` — verify `ctx.ui_checkout` is populated with cart_id, discount_code
- `test_checkout_no_cart_returns_error` — verify checkout returns error when no cart_id

## Frontend Flow (for reference, not implemented here)

1. AI calls `add_to_cart` → SSE 先后发射两个事件（add_to_cart 先，product_cards 后）：
   - `add_to_cart` 事件：`{product_id: "gid://...", selected_variant_id: "..." | null, quantity: 1}` — 纯意图信号，前端先存为 pending state
   - `product_cards` 事件：`{cards: [{product_card_data}]}` — 复用现有商品卡组件渲染，前端合并 pending intent 一次性渲染带加购 UI 的商品卡
   - 前端通过 `product_id` 关联：`add_to_cart.product_id` → 存为 pending → `product_cards.cards[].product_id` 匹配时一次性渲染
   - 若 `product_cards` 未到达（card 提取失败），前端已有 `add_to_cart` intent，可主动 fallback 查询
2. Frontend 处理 `add_to_cart` 信号：
   - `selected_variant_id` 非空 → 单变体，前端直接执行 `cartCreate`/`cartLinesAdd`，调用 `/chat/sync-cart` 同步购物车状态即可，无需发送用户消息——AI 已通过 tool return 回复"好的，我帮您把该商品加入购物车"，cart 状态通过 `/chat/sync-cart` 已持久化，用户下次交互（如说"结账"）时 AI 自然能读到最新 cart
   - `selected_variant_id` 为 null → 多变体，从商品卡 variants 数据中渲染变体选择器，用户选择后执行 Shopify API → `/chat/sync-cart`
3. AI 收到用户消息 → 调用 `checkout` → SSE 发射 `checkout` 事件: `{discount_code}`
4. 前端收到 `checkout` 事件 → 执行结算流程：
   a. 如有 `discount_code`，先调 `cartDiscountCodesUpdate` 将折扣应用到 Cart
   b. 调 `cartQuery` 获取最新 Cart 状态（含折后价格）+ checkout URL
   c. 展示结算确认对话框（含折后价格明细），用户确认后跳转 checkout URL

## Files Changed (summary)

| File | Action |
|------|--------|
| `src/agents/context.py` | Add `ui_add_to_cart` (list), `ui_checkout`; remove `pending_cart_result`, `pending_checkout_result`, `ui_variant_selector` |
| `src/tools/add_to_cart.py` | Rewrite as local tool: `needs_approval=False`, append intent to list, no Shopify API |
| `src/tools/checkout.py` | Rewrite as local tool: `needs_approval=False`, store intent, no Shopify API |
| `src/tools/product_search.py` | Remove `ui_variant_selector` construction code (L93-114) |
| `src/api/streaming.py` | Move all UI payload emission from per-iteration check to `ToolCallOutputItem` branch; add `ui_add_to_cart` → `product_cards` + `add_to_cart` paired event emission, `ui_checkout` → `checkout` event emission; remove `pending_checkout` → `checkout_card`; remove `variant_selector` event emission; refactor `ui_discounts`/`ui_reviews`/`ui_bundles` emission to same `ToolCallOutputItem` scope |
| `src/api/app.py` | Remove add_to_cart/checkout HITL branches from `/chat` and `/chat/approve`; add `POST /chat/sync-cart` |
| `src/api/schemas.py` | Add `CartSyncRequest` schema |
| `src/agents/sales_agent.py` | Update PURCHASE routine instructions |
| `tests/test_integration.py` | Replace Shopify API tests with intent-storage tests |

## What We Keep (important)

- `hitl.py` and `/chat/approve` endpoint — `return_tool` still needs HITL
- `extract_product_card_by_id()` — still used for add_to_cart 对应的 product_cards 事件商品卡数据
- `ctx.cart_id`, `ctx.cart_items`, `ctx.current_variant_id` — written by `/chat/sync-cart`; `cart_id` still read by checkout tool; `cart_items` kept for potential future use but no longer emitted in checkout event

## What We Remove (and why)

| 移除项 | 原因 |
|--------|------|
| `ui_variant_selector` 字段 | `product_cards` 事件已包含完整 variants 数据（含 color/size/in_stock），前端可自行派生变体选项。变体选择改由 `add_to_cart` 信号的 `selected_variant_id` 字段触发——时机更准确（用户决定加购时才需选变体），且避免了 `variant_selector` 与 `add_to_cart` 事件的功能重叠 |
| `variant_selector` SSE 事件 | 同上，由 `add_to_cart` 纯意图信号 + `product_cards` 渲染事件共同承担变体选择触发 |
| `product_search` 中构建 `ui_variant_selector` 的代码 | 不再需要，product_search 只需返回商品数据即可 |

## Verification

1. Run `pytest tests/test_integration.py -v` — all 4 new tests pass
2. Manual smoke test: send "I want to buy this" → verify SSE emits `add_to_cart` event with product card
3. Manual smoke test: call `/chat/sync-cart` → verify context persists cart_id
4. Manual smoke test: send "checkout" → verify SSE emits `checkout` event with `{cart_id, discount_code}`
5. Verify `return_tool` HITL still works (no regression)
