# Fix: Past-tense Add-to-Cart → Checkout Race Condition

## TL;DR

用户点前端"加购"按钮后，Agent 在 past-tense 消息（"I've added X to my cart"）下应**直接调 `checkout`**，但因为前端 cart snapshot 写入 Redis 比 chat 消息发送晚约 1 秒，`checkout` 工具读 Redis cart 时为空，返回 "cart is empty"，Agent fallback 到 `add_to_cart` + 询问 "准备好结账了"，导致成交链路反而多了一轮。

**修复方案（方案 D）**：删除 `checkout` 工具里的 Redis cart 检查。`checkout` 是 local signal tool，不调 Shopify API，只 emit SSE 事件让前端渲染按钮。Redis cart snapshot 是前端同步过来的**滞后镜像**，不是 source of truth——前端真实 Shopify cart 才是。用滞后镜像 gate 高保真动作是设计缺陷，删除检查后职责更清晰：`view_cart` 负责"读 cart 内容"，`checkout` 只负责"推进结账"。

---

## 1. 背景

### 1.1 业务流程

顾客在 your-shop 店铺点商品卡片上的"加购"按钮，预期链路：

1. 前端调 Shopify `/cart/add.js` 把商品加入购物车
2. 前端把最新购物车快照 POST 到 `/api/chatbot/customer/cart`，后端写 Redis
3. 前端构造本地化文案 `"I've added X to my cart"`，通过 OpenIM `sendTextMessage` 发给 bot
4. 后端 agent 收到消息，识别为 past-tense add-to-cart，**直接调 `checkout`**（不再问 "ready to check out?"）
5. `checkout` 工具记录 intent → 返回 "Checkout intent recorded"
6. SSE emit `checkout` 事件 → 前端渲染 checkout 按钮

### 1.2 已上线的 prompt 改动（commit `34d2014`）

`src/agent_core/sales_agent.py:113-119` 的 `PURCHASE Routine 1.a` 已改为：

```
a. PAST TENSE — user says they have ALREADY added (e.g., "I've added X to my cart",
   "I added X", "已经加入购物车", "已加入购物车", "カートに追加しました"):
   do NOT call add_to_cart again. The frontend already executed the Shopify Cart API
   and synced the cart. Instead: briefly acknowledge (ONE short sentence), then
   IMMEDIATELY call checkout to advance the flow — do NOT ask "ready to check out?"
   or wait for confirmation. You MAY call discount_query first if not yet checked
   this session, then pass the applicable code to checkout.
```

部署到测试服（`your-test-server:9876`）后，在 your-shop 店铺用真实账号测试发现：Agent 仍然出现 "请问您现在准备好结账了" 的表述。

---

## 2. 根因定位

### 2.1 通过 trace 还原的真实执行时序

session_id `CAm7yOz0UmW39s7`，trace_id `trace_4dd56805ddae4c1ab2da49e62563ba07`：

| 时间戳（秒.毫秒） | 事件 | 来源 |
|---|---|---|
| `1785819425.54` | Agent turn 1 LLM 输出 "我已为您确认购物车。现在为您申请并准备结账" + 调 `checkout` | `traces.jsonl` span 3 |
| `1785819425.60` | `checkout` 工具读 Redis `customer:cart:your-shop:CAm7yOz0UmW39s7` → **空** → 返回 "Checkout blocked: cart is empty" | `run.log` |
| `1785819426.40` | Agent turn 2 fallback：调 `add_to_cart`（variant_id=`44365049692217`） | span 6/7 |
| **`1785819428.43`** | **前端 `/api/chatbot/customer/cart` 才把 cart snapshot 写入 Redis**（`clientTs=1785819428426` ms） | Redis `LRANGE customer:cart:your-shop:CAm7yOz0UmW39s7 0 0` |
| `1785819427.72` | Agent turn 3 LLM 输出 "已经为您将 X 成功加入购物车！**请问您现在准备好结账了**" | span 9 |

**结论**：prompt 改动其实生效了（turn 1 立即调 `checkout`，没问 "ready?"）。问题是 cart snapshot 比 `checkout` 调用**晚 ~3 秒**才写入 Redis。但进一步分析后，**真正的问题不是时序，而是 `checkout` 工具不该检查 Redis cart**。

### 2.2 为什么 Redis 检查是设计缺陷

`checkout` 是 local tool，不调 Shopify API，只做两件事：设 `ctx.ui_checkout` → SSE emit `checkout` → 前端渲染按钮。它本质上是**信号工具**，不是状态验证工具。

Redis cart snapshot 是前端同步过来的**滞后镜像**，不是 source of truth：

- 前端刚执行 `/cart/add.js` 成功 → 真实 Shopify cart 非空（source of truth）
- 但 Redis 还没写入 → 检查说"空"（镜像滞后）
- 这正是我们遇到的 race condition

**用滞后镜像去 gate 高保真动作，逻辑上就是错的。** 前端真实 cart 有东西，agent 也判断该 checkout 了，却被一个还没同步过来的镜像拦住——这是设计缺陷，不是时序 bug。

### 2.3 保留检查的唯一价值（及为什么不够）

防止 agent 幻觉：用户没加购就说 "checkout"，agent 误调 → 没检查的话前端渲染按钮 → 用户点了进 Shopify 发现空车。

但这个场景：
1. agent prompt 已约束（`PURCHASE Routine 1.b`："User confirms cart/proceed → call checkout"）
2. 即便发生，Shopify 空结账页是可恢复的 UX 问题
3. 反观当前 bug：检查阻止了合法 checkout，是**成交杀手**

而且检查连"用户跨 session 回来结账"这种场景都防不住——Redis snapshot 还在（TTL 7 天），检查通过，但实际 Shopify cart 早清空了。**检查既不必要也不充分。**

### 2.4 前端调用链时序分析（佐证）

前端文件：`/path/to/your/repos/algo/kiko-chatbot/frontend/example-chatbot/extensions/ai-chatbot/assets/ai-chatbot.js`

`/cart/add.js` 响应回来后，触发**两个并行分支**，互不 await：

| 分支 | 触发位置 | 延迟 | 作用 |
|---|---|---|---|
| A：发 chat 消息 | `ai-chatbot.js:7456`（多变体）/ `:7786`（单变体），在 `addVariantAndNotify` / `handleProductCardAddToCart` 里 `await addUserMessage` | **0ms**（add.js 响应后立即） | OpenIM `sendTextMessage` 把 "I've added X" 发给 bot → 后端 agent 立即开始 turn 1 |
| B：cart sync | `ai-chatbot.js:18095` 全局 fetch 拦截器 `_handleMutJson` → `cartSyncNotify` → `cartSyncPost` | **1000ms 防抖**（`ai-chatbot.js:3242` `setTimeout`）+ 网络 RTT | POST `/api/chatbot/customer/cart` → 后端写 Redis `customer:cart:<shop>:<imId>` |

分支 A 比分支 B 早约 1 秒发出。但这只是 race condition 的**触发器**，不是根因。即便修好前端时序（方案 A），`checkout` 工具读 Redis 这件事本身仍然脆弱——任何前端 sync 延迟、网络抖动、Redis 故障都会让合法 checkout 被拒。

### 2.5 后端写入路径（确认无延迟）

`/path/to/your/repos/chatbot-api` 仓库：

- `POST /api/chatbot/customer/cart` handler：`internal/controller/chatbot_customer.go:761` `CustomerSaveCart`
- Redis 写入：`internal/repository/cache/customer/cart.go:48-90` `redisCartCache.Save`
- 写入方式：`TxPipeline` 发 `LPUSH` + `LTRIM 0 4` + `EXPIRE 7d`，一次 RTT
- key 格式：`customer:cart:<shopName>:<customerImId>`，其中 `customerImId` 来自 customer JWT token 的 `claims.ImId`
- **无 MySQL、无异步任务、无 MQ**，全程同步，<5ms

agent 端 `session_id` 与 cart key suffix 是同一个值：

- `chat.go:1854` `StreamRequest.SessionID = customerImId`（注释："会话连续性按顾客维度"）
- agent 读 cart 的 Redis key：`customer:cart:<shop>:<session_id>`（`src/api/app.py:395`、`src/tools/view_cart.py:18`）

后端无阻塞点，但**后端无延迟不等于 `checkout` 检查合理**——前端 sync 时序本身就是不可控的。

---

## 3. 修复方案（方案 D：删除 `checkout` 的 Redis cart 检查）

### 3.1 核心思路

`checkout` 回归"纯信号工具"语义：agent 决定该结账 → 调 `checkout` → emit SSE → 前端渲染按钮。**不读 Redis，不 gate 状态**。

职责分离：
- `view_cart`：读 Redis cart，agent 想知道 cart 内容时调（这才是读 Redis 的正确用途）
- `checkout`：纯信号工具，agent 判断该推进结账时调

### 3.2 改动清单

#### 改动 1：`src/tools/checkout.py` — 删除 Redis cart 检查

```python
"""checkout tool — local tool that records checkout intent.

Pure signal tool: stores intent data on AgentContext.ui_checkout, which the SSE
layer emits as a checkout event. The frontend renders a checkout button and
executes the actual Shopify checkout flow independently.

Deliberately does NOT read the Redis cart snapshot to gate the call. The Redis
snapshot is a lagging mirror synced by the frontend after `/cart/add.js`
succeeds; the frontend's real Shopify cart is the source of truth. Checking
Redis would reject legitimate checkouts when the sync hasn't landed yet (race
condition observed in past-tense add-to-cart flow). If the agent incorrectly
calls checkout on an empty cart, the user simply sees an empty Shopify checkout
page — recoverable, and preferable to blocking a valid checkout.
"""
import logging

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext

logger = logging.getLogger(__name__)


@function_tool(needs_approval=False)
async def checkout(
    context: RunContextWrapper[AgentContext],
    discount_code: str | None = None,
) -> str:
    """Proceed to checkout. Call this when the user is ready to check out.

    Emits a checkout event to the frontend, which renders a checkout button.
    The frontend's Shopify cart is the source of truth — this tool does not
    validate cart contents.

    Args:
        discount_code: Optional discount/promo code to apply at checkout.
    """
    ctx = context.context

    ctx.ui_checkout = {
        "discount_code": discount_code,
    }

    logger.info(
        "[checkout] Intent recorded: discount_code=%s",
        discount_code,
    )
    return "Checkout intent recorded. The frontend will render a checkout button for the customer to complete the order."
```

变化：
- 删除 `import json` 和 `from src.tools.view_cart import do_view_cart`
- 删除 `do_view_cart(ctx)` 调用和后续的 JSON 解析 + cart 非空校验（约 15 行）
- docstring 从 "Only call this AFTER add_to_cart has been called — there must be an existing cart" 改为 "Call this when the user is ready to check out"
- 模块 docstring 增加说明为什么故意不读 Redis

#### 改动 2：无需改动

- agent 端 prompt（`sales_agent.py:113-119`）不变——1.a 已明确 past-tense = cart 已就绪，1.b 已明确 intent = 调 add_to_cart 后等，第 5 条 "Cart review questions → call view_cart" 已把"读 cart 内容"职责交给 `view_cart`
- 前端（`/path/to/your/repos/algo/kiko-chatbot`）不变——不引入 `forceCartSyncNow`，不重构 `addVariantAndNotify` / `handleProductCardAddToCart`
- 后端 `chatbot-api` 不变
- streaming 层不变——`checkout` SSE emit 逻辑（`src/api/streaming.py:419-423`）依赖 `ctx.ui_checkout`，与 Redis 检查无关

---

## 4. 方案对比

| 维度 | 方案 A（前端时序修复） | 方案 D（删除检查） |
|------|----------------------|------------------|
| 改动位置 | 前端 `ai-chatbot.js` 1 文件 3 处 + 新 helper | 后端 `checkout.py` 1 文件 ~15 行删除 |
| 复杂度 | async/await 重构、新 helper、防抖绕过 | 删除代码 |
| 根本性 | 修复时序（治标） | 消除设计缺陷（治本） |
| 风险 | 前端时序改动可能影响其他流程；force sync 失败退回原 bug | agent 误调 checkout 时无 safety net；极端场景下 Shopify 空结账页 |
| 副作用 | force sync 增加 ~100-300ms 加购延迟 | 无 |
| 职责分离 | `checkout` 仍读 Redis，职责模糊 | `view_cart` 读 cart / `checkout` 推进结账，职责清晰 |
| 依赖 | 依赖前端 sync 时序正确 | 不依赖前端时序 |

**选 D 的理由**：

1. **治本**：消除"用滞后镜像 gate 高保真动作"的设计缺陷，不依赖前端时序
2. **最小改动**：1 文件 ~15 行删除，无新代码、无新依赖
3. **职责清晰**：`view_cart` 和 `checkout` 各司其职
4. **失败模式更优**：方案 A 的失败兜底是退回原 bug（成交杀手）；方案 D 的失败模式是 Shopify 空结账页（可恢复的 UX 问题）

---

## 5. 验证方式

### 5.1 后端验证

部署到测试服后，登录 `your-test-server` 看 `run.log`，确认 past-tense 消息触发后：

- `checkout` 工具**不再**返回 "Checkout blocked: cart is empty"
- `checkout` 返回 "Checkout intent recorded"
- `[checkout] Intent recorded: discount_code=...` 日志出现
- 不再出现 `[checkout] Rejected: empty or unreadable cart snapshot`

### 5.2 SSE 验证

前端 SSE 流里应出现 `event: checkout`，agent 文本为简短 ack + "I have initiated the checkout" 类表述，**不出现** "准备好结账了 / ready to check out?" 等询问句。

### 5.3 端到端验证

在 your-shop 店铺点加购按钮，观察：

1. Agent ack 一句话后立即调 `checkout`（不再 fallback 到 `add_to_cart`）
2. 前端收到 `event: checkout` SSE，渲染 checkout 按钮
3. 用户点 checkout 按钮跳转 Shopify 结账页，**购物车内容应与前端 `/cart/add.js` 加入的商品一致**（验证前端真实 cart 是 source of truth）

### 5.4 回归

- intent 路径（用户说 "add X to my cart"）：agent 仍调 `add_to_cart` → 前端渲染 variant selector / 加购 → 用户点加购按钮 → 进 past-tense 流程 → `checkout`。整条链路不变。
- cart 查询路径（用户问 "what's in my cart"）：agent 仍调 `view_cart` 读 Redis。不变。
- agent 误调场景：理论上 agent 在空车场景下误调 `checkout`，前端渲染按钮，用户点击进 Shopify 空结账页。此场景由 prompt 约束（`PURCHASE Routine 1.b`）防止，不靠工具层 gate。

---

## 6. 风险与边界

### 6.1 agent 误调 checkout 的 safety net 消失

删除检查后，agent 在空车场景下误调 `checkout` 不再被工具层拦截。缓解：

- prompt 已约束 `PURCHASE Routine`：past-tense 检测（`is_past_tense_add_to_cart`）+ 1.a/1.b 分支已明确何时调 `checkout`
- 即便发生，Shopify 空结账页是可恢复的 UX 问题，用户返回即可
- 反观原 bug：检查阻止合法 checkout，是**成交杀手**——UX 上"误调空结账"远比"合法 checkout 被拒"可接受

### 6.2 不引入前端时序修复

方案 D 不动前端。前端 cart sync 的 1000ms 防抖、hash 去重、fetch 拦截器全部保留。后续如果其他场景需要"agent 端读到最新 cart"（比如 `view_cart` 想看实时 cart），可以再考虑前端时序优化，但与 `checkout` 解耦。

### 6.3 跨 session 回来结账

用户上一 session 加购、关闭页面、再回来发 "checkout"，Redis snapshot 还在（TTL 7 天），但实际 Shopify cart 早清空了。删除检查前后的对比：

- 删除前：`checkout` 读 Redis → 非空 → 通过 → 前端渲染按钮 → 用户点 → Shopify 空车（检查通过但实际空，**false positive**）
- 删除后：`checkout` 不检查 → 前端渲染按钮 → 用户点 → Shopify 空车（同样的 false positive）

两种情况结果一样，但删除后至少不会因 Redis 滞后而误拒合法 checkout。**Redis 检查在这个场景下本就防不住**，删除它不增加风险。

### 6.4 监控建议

上线后观察 `run.log`：

- `[checkout] Intent recorded` 出现频率应显著上升（因为不再被 Redis 检查拦截）
- 如果同时出现 agent 在空车场景下误调的告警（比如前端反馈用户点了 checkout 按钮但 Shopify 空车），考虑加强 prompt 约束，而不是恢复 Redis 检查

---

## 7. 待 review 的事项

请架构师重点 review：

1. **方案选择**：方案 D（删除检查）vs 方案 A（前端时序修复）vs 方案 C（agent 端 past-tense 检测后主动等 Redis cart 出现）。我们选 D 的理由是治本、最小改动、职责清晰。是否认同？

2. **safety net 消失**：删除检查后，agent 误调 `checkout` 不再被工具层拦截，依赖 prompt 约束。是否需要在其他层补 safety net（比如前端收到 `event: checkout` 后先校验本地 cart 再渲染按钮）？

3. **docstring 措辞**：`checkout` 工具的新 docstring 写 "Call this when the user is ready to check out"，是否需要更严格地约束为 "Call this only after the user has confirmed they want to check out, or after a past-tense add-to-cart message"?

4. **前端是否需要配套改动**：方案 D 不动前端，但前端收到 `event: checkout` 后渲染按钮的逻辑是否需要校验本地 Shopify cart 状态？如果前端本地 cart 为空却收到 `event: checkout`，应该渲染按钮还是静默丢弃？

5. **回归范围**：除了 your-shop 的 past-tense 流程，是否还有其他店铺、其他场景依赖 `checkout` 的 Redis 检查行为？比如某些店铺的 agent 在 `checkout` 前会先调 `view_cart` 确认，这种链路删除检查后行为是否一致？

---

## 附录 A：相关文件清单

### 前端（`/path/to/your/repos/algo/kiko-chatbot`，方案 D 不改动）

| 作用 | 文件:行号 |
|---|---|
| 加购按钮 click 绑定 | `frontend/example-chatbot/extensions/ai-chatbot/assets/ai-chatbot.js:11123` |
| 单变体加购 handler | `ai-chatbot.js:7741` `handleProductCardAddToCart` |
| 多变体加购 handler | `ai-chatbot.js:7447` `addVariantAndNotify` |
| Shopify `/cart/add.js` 调用 | `ai-chatbot.js:22149` `aiChatbotAddVariantToCart` |
| 全局 fetch 拦截器 | `ai-chatbot.js:18043` `_installFsCartListener` |
| cart sync 防抖 | `ai-chatbot.js:3239` `cartSyncNotify` |
| cart sync POST | `ai-chatbot.js:3217` `cartSyncPost` |
| 加购文案模板 | `ai-chatbot.js:7210` `VARIANT_ADDED_MSG` |

### 后端（`/path/to/your/repos/chatbot-api`，方案 D 不改动）

| 作用 | 文件:行号 |
|---|---|
| 路由注册 | `internal/controller/chatbot.go:204` |
| Handler 入口 | `internal/controller/chatbot_customer.go:761` `CustomerSaveCart` |
| Redis 写入 | `internal/repository/cache/customer/cart.go:48` `redisCartCache.Save` |
| Redis key 模板 | `internal/repository/cache/customer/cart.go:135` `cartListKey` |
| agent session_id = customerImId | `internal/controller/chat.go:1854` |

### Agent 端（`/path/to/your/repos/openai_agents`，方案 D 改动 `checkout.py`）

| 作用 | 文件:行号 |
|---|---|
| past-tense 检测 | `src/agent_core/sales_agent.py:37` `PAST_TENSE_ADD_TO_CART_PATTERNS` |
| past-tense flag 设置 | `src/api/app.py:842` `ctx.skip_product_cards = is_past_tense_add_to_cart(req.message)` |
| **`checkout` 工具（改动）** | `src/tools/checkout.py:17` |
| ~~`checkout` 读 Redis cart（删除）~~ | ~~`src/tools/checkout.py:34` `do_view_cart(ctx)`~~ |
| cart snapshot Redis key | `src/api/app.py:395` `_cart_key` |
| `view_cart` 工具（读 cart 内容的正确入口） | `src/tools/view_cart.py:54` |
| `PURCHASE Routine 1.a` prompt | `src/agent_core/sales_agent.py:113-119` |
| streaming skip product_cards | `src/api/streaming.py:435` |
| streaming checkout SSE emit | `src/api/streaming.py:419-423` |

---

## 附录 B：已上线 prompt 改动 diff（commit `34d2014`）

```diff
--- a/src/agent_core/sales_agent.py
+++ b/src/agent_core/sales_agent.py
@@ -114,9 +114,10 @@ Determine the current stage from conversation history (stages can move backward
    a. PAST TENSE — user says they have ALREADY added (e.g., "I've added X to my cart",
       "I added X", "已经加入购物车", "已加入购物车", "カートに追加しました"):
       do NOT call add_to_cart again. The frontend already executed the Shopify Cart API
-      and synced the cart. Instead: briefly acknowledge, then move toward checkout —
-      call discount_query if not yet checked this session, ask if they're ready to check out,
-      or call checkout when they confirm.
+      and synced the cart. Instead: briefly acknowledge (ONE short sentence), then
+      IMMEDIATELY call checkout to advance the flow — do NOT ask "ready to check out?"
+      or wait for confirmation. You MAY call discount_query first if not yet checked
+      this session, then pass the applicable code to checkout.
    b. INTENT/REQUEST — user wants to add ("add X to my cart", "I'll take X", "加购"):
       call add_to_cart with product_id (REQUIRED). User specified variant (size/color):
       pass variant_id; otherwise variant_id=null. After add_to_cart, say response text and wait.
```

---

## 附录 C：方案 D 改动 diff

```diff
--- a/src/tools/checkout.py
+++ b/src/tools/checkout.py
@@ -1,59 +1,38 @@
-"""checkout tool — local tool that records checkout intent.
-
-No longer calls Shopify API. Stores intent data on AgentContext.ui_checkout,
-which the SSE layer emits as a checkout event. Frontend executes the actual
-Shopify checkout flow independently.
-"""
-import json
-import logging
-
-from agents import RunContextWrapper, function_tool
-from src.agent_core.context import AgentContext
-from src.tools.view_cart import do_view_cart
-
-logger = logging.getLogger(__name__)
-
-
-@function_tool(needs_approval=False)
-async def checkout(
-    context: RunContextWrapper[AgentContext],
-    discount_code: str | None = None,
-) -> str:
-    """Proceed to checkout with the items in the shopping cart.
-
-    Only call this AFTER add_to_cart has been called — there must be
-    an existing cart. Do NOT call this without a cart.
-
-    Args:
-        discount_code: Optional discount/promo code to apply at checkout.
-    """
-    ctx = context.context
-    # Read the cart snapshot directly from Redis at decision time so the
-    # checkout gate reflects the freshest cart state, not the turn-start
-    # cache. Reuses view_cart's read to keep a single parse path.
-    cart_json = await do_view_cart(ctx)
-    try:
-        cart_data = json.loads(cart_json)
-    except json.JSONDecodeError:
-        logger.warning("[checkout] Failed to parse cart snapshot: %s", cart_json)
-        return (
-            "Checkout blocked: unable to read the shopping cart. "
-            "Tell the customer that the cart could not be read and ask them to try again shortly."
-        )
-    cart = cart_data.get("cart")
-    if not cart or not cart.get("items"):
-        logger.info("[checkout] Rejected: empty or unreadable cart snapshot")
-        return (
-            "Checkout blocked: the shopping cart is empty. "
-            "Tell the customer that the cart is empty and ask them to add items before checking out."
-        )
-
-    ctx.ui_checkout = {
-        "discount_code": discount_code,
-    }
-
-    logger.info(
-        "[checkout] Intent recorded: discount_code=%s",
-        discount_code,
-    )
-    return "Checkout intent recorded. The frontend will render a checkout button for the customer to complete the order."
+"""checkout tool — local tool that records checkout intent.
+
+Pure signal tool: stores intent data on AgentContext.ui_checkout, which the SSE
+layer emits as a checkout event. The frontend renders a checkout button and
+executes the actual Shopify checkout flow independently.
+
+Deliberately does NOT read the Redis cart snapshot to gate the call. The Redis
+snapshot is a lagging mirror synced by the frontend after `/cart/add.js`
+succeeds; the frontend's real Shopify cart is the source of truth. Checking
+Redis would reject legitimate checkouts when the sync hasn't landed yet (race
+condition observed in past-tense add-to-cart flow). If the agent incorrectly
+calls checkout on an empty cart, the user simply sees an empty Shopify checkout
+page — recoverable, and preferable to blocking a valid checkout.
+"""
+import logging
+
+from agents import RunContextWrapper, function_tool
+from src.agent_core.context import AgentContext
+
+logger = logging.getLogger(__name__)
+
+
+@function_tool(needs_approval=False)
+async def checkout(
+    context: RunContextWrapper[AgentContext],
+    discount_code: str | None = None,
+) -> str:
+    """Proceed to checkout. Call this when the user is ready to check out.
+
+    Emits a checkout event to the frontend, which renders a checkout button.
+    The frontend's Shopify cart is the source of truth — this tool does not
+    validate cart contents.
+
+    Args:
+        discount_code: Optional discount/promo code to apply at checkout.
+    """
+    ctx = context.context
+
+    ctx.ui_checkout = {
+        "discount_code": discount_code,
+    }
+
+    logger.info(
+        "[checkout] Intent recorded: discount_code=%s",
+        discount_code,
+    )
+    return "Checkout intent recorded. The frontend will render a checkout button for the customer to complete the order."
```
