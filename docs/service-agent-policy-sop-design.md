# ServiceAgent 政策与知识库查询设计

## 背景

当前 ServiceAgent 在处理退换货、Shipping Policy、Purchase Options Cancellation Policy 等政策类问题时存在缺陷：

1. **政策查询与知识库查询割裂**：`SERVICE_ROUTINE` 的 Return/Exchange 段只调 `policy_query`，不调 `knowledge_search`
2. **知识源覆盖不全**：商家既可能在 Shopify 后台配置政策，也可能以文档形式上传到知识库，还可能两者都有，但当前架构只查一个源
3. **`policy_query` 返回粗糙**：返回 1500 字 HTML blob，LLM 难以引用具体条款（如损坏处理条款 §6）
4. **KB 工具描述锚定偏差**：`knowledge_search` 描述只示例了产品维度，业务 SOP 不在内
5. **KB 文档级工具未注册**：`list_knowledge_files` 和 `read_knowledge_document` 文件存在但未注册到任何 agent

## 目标

让 ServiceAgent 在回答政策类问题时：
- 同时查询 Shopify policy 和知识库 SOP
- 按优先级整合（KB SOP > Shopify policy，但冲突时见 §冲突处理）
- 分别注明来源，可溯源
- 未配置时能明确信号并降级到另一源
- 转人工时附上政策依据

## 四种场景穷举

| 场景 | Shopify policy | KB 文档 | 期望行为 |
|---|---|---|---|
| 1 | ✅ 配置 | ❌ 无 | 用 Shopify policy 回答 |
| 2 | ❌ 未配置 | ✅ 有 SOP | 用 KB SOP 回答，注明来源 |
| 3 | ✅ 配置 | ✅ 有 SOP | **KB 优先**（商家专门上传的更具体），Shopify policy 作补充，分别引用；**冲突时见 §冲突处理** |
| 4 | ❌ 未配置 | ❌ 无 | "I don't have that information" + transfer_to_human |

**场景 3 是关键**：商家既在 Shopify 配了模板政策，又上传了更具体的 SOP（比如模板说"48小时内联系"，KB SOP 说"请拍照后通过邮件发起，我们24小时内回复"）。这时要**以 KB SOP 为准，Shopify policy 作背书**，而不是二选一。

## 设计原则：并行查询 + 源优先级 + 源归因

**不采用聚合工具**（`query_policy` 内部 fan-out），而是让 LLM 在同一轮并行调用 `policy_query` + `knowledge_search`。

### 与聚合工具的对比

| 维度 | 聚合工具 | 并行调用（推荐） |
|---|---|---|
| 保证双源查询 | ✅ 强制 | ⚠️ 依赖 prompt，但可用静态规则强约束 + 实施前验证门槛 |
| LLM 看到原始来源 | ❌ 合并后丢失边界 | ✅ 两个工具结果独立可见 |
| KB 查询质量 | ❌ 工具内部构造查询，僵硬 | ✅ LLM 根据用户问题构造精准查询 |
| 后续扩展（加新政策类型）| 改工具内部 | 改 prompt + policy_query 映射 |
| 调试 | 单工具内部黑盒 | trace 中两个 function span 清晰可追 |
| 工具膨胀 | +1 新工具 | 不新增 |

聚合工具的"强制双源"优势在 prompt 强约束下可以同等实现，而它牺牲的"LLM 看原始来源"和"KB 查询灵活性"才是更贵的。所以选并行调用。

### 上一轮 trace 没触发 KB 的根因

上一轮 `SERVICE_ROUTINE` 的 Return/Exchange 段写的是：
```
1. Check return policy via policy_query ...
2. Self-service return is NOT currently supported
3. ... transfer_to_human
```
**根本没提 `knowledge_search`**。LLM 严格按例程走，所以只调了 `policy_query`。这是 prompt 漏写，不是并行调用不可靠。修 prompt 即可——但**是否真的可可靠并行，需通过 §实施前验证门槛 确认**。

## 具体设计

### 1. `SERVICE_ROUTINE` 政策段改写（核心）

替换 `src/agent_core/service_agent.py:46-50` 的 Return/Exchange 段为通用政策查询矩阵：

```
## Policy & SOP Query (Returns, Shipping, Cancellation, Damages, Exchanges)

Step 1 — 路由政策类型
  - 退货/退款/损坏/换货 → policy_type="return"
  - 发货/运费/物流时效 → policy_type="shipping"
  - 取消订阅/预订单/试用 → policy_type="cancellation"
  - 跨多个类型 → 对每个类型分别调 policy_query，knowledge_search 用合并查询

Step 2 — 并行调用（同一轮，两个 tool_call）
  • policy_query(policy_type=<type>)          ← Shopify 后台政策
  • knowledge_search(query=<含 policy_type 的查询>)  ← 商家上传的 SOP

  knowledge_search 查询构造示例：
    用户问"我的包裹坏了" + policy_type=return → query="return refund damaged package procedure"
    用户问"订阅怎么取消" + policy_type=cancellation → query="subscription cancellation procedure"
  query 用用户消息的语言构造（中→中、德→德），bilingual 检索会处理跨语言匹配

Step 3 — 整合（KB 优先，冲突时见 §冲突处理）
  - KB 有内容 + Shopify 有内容 → 以 KB SOP 为主，Shopify policy 作补充，分别注明来源
  - KB 有内容 + Shopify 未配置 → 用 KB SOP，注明"per merchant's documented procedure"
  - KB 无内容 + Shopify 有内容 → 用 Shopify policy
  - KB 无内容 + Shopify 未配置 → "I don't have that information" + transfer_to_human
  - policy_query 返回 ERROR（非"未配置"）→ 不当作"未配置"，直接用 KB；
    若 KB 也无，transfer_to_human 并在 summary 注明 policy_query 故障

Step 4 — 执行类需求（用户要实际退货/取消/退款）
  → transfer_to_human，summary 附上引用的政策节 + Shopify policy URL + KB 文件名
  → 人工坐席接手即知商家政策依据

Step 5 — 引用规范（用户视角，不暴露工具/系统名）
  - 引用 Shopify policy: "根据我们的退货政策..."（不提 "Shopify" 或 "policy_query"）
  - 引用 KB SOP: "根据我们店上传的《退货处理流程》..."（不提 "knowledge_search" 或 "知识库"）
  - 不要混为一谈
  - 注意：用户消息中不得出现 [Shopify admin] / [KB: filename] 这种系统标签；
    精确源标签只用于 transfer_to_human 的 summary（用户不可见）
```

**说明**：原计划的 "KB 切片不足时深入"（`list_knowledge_files` + `read_knowledge_document`）步骤暂时移除，因为这两个工具尚未实现完成。后续工具就绪后可补回为 Step 4，原 Step 4/5 顺延。

### 2. 静态规则补充（`_SERVICE_STATIC_RULES_TEMPLATE`）

`src/agent_core/service_agent.py:105-112` 增加以下强约束：

```
- For ANY policy or procedure question (returns, refunds, shipping, cancellation,
  damages, exchanges), you MUST call BOTH policy_query AND knowledge_search in the
  SAME turn — never just one. The merchant may have uploaded a more specific SOP
  than what's configured in Shopify, OR may not have configured Shopify policy at all.
- When KB and Shopify policy both return content, prefer KB SOP (merchant-specific)
  and cite Shopify policy as supplementary. Always attribute sources in your response.
- When citing knowledge_search results, verify the chunk is actually a procedure/policy
  statement, not an incidental mention of keywords like "return" or "shipping" in
  product manuals. If unclear, treat as no KB hit.
```

### 3. `policy_query` 轻量清理（不做激进的 JSON 分节）

`src/tools/service/policy_query.py` 改动：

- **HTML 标签剥离**：`<p>`, `<br>`, `&amp;`, `&nbsp;` → 纯文本，节省 token、提升 LLM 可读性
- **保留原文分节标题**：如 "1. Return Window", "6. Damages, Defective, or Incorrect Items"，让 LLM 能引用具体节
- **未配置时返回明确信号**：`"Shopify {policy_type} policy is not configured."`（一句话，不再多余引导 LLM 去调 knowledge_search，因为并行调用时已经调了）
- **错误与未配置区分**：API 报错时返回 `"ERROR: <短错误描述>"`，让 LLM 能区分"未配置"与"工具故障"
- **`POLICY_MAP` 补全**：增加 cancellation 相关映射——**实施前必须先核实 Shopify REST `/policies.json` 是否返回 cancellation policy**（见 §实施前验证门槛 #2）
- **不返回 JSON 结构**，仍返回文本——LLM 处理文本更自然，也避免过度结构化的问题

**关键**：不做激进的 `{sections: [{id, title, body}]}` 结构化。保留文本形态，让 LLM 自己引用具体节。这样即使商家配置的政策格式不标准（没有编号节），也能正常工作。

### 4. `knowledge_search` 描述校准（`src/tools/knowledge_search.py:18-23`）

```
Search the merchant's knowledge base for product documentation OR business SOPs.

Use this for:
- Product specs, manuals, troubleshooting, warranty details
- Merchant-defined business SOPs: return/refund procedures, damage handling,
  shipping exceptions, cancellation rules, exchange workflows
- Any policy-like question — ALWAYS call this in parallel with policy_query

Args:
    query: Search query. For policy questions, include the policy type
           (e.g., "return refund damaged package procedure").
```

### 5. `transfer_to_human` summary 增强

转人工时 summary 自动附上引用的政策来源（这部分通过 prompt 引导，不改 `transfer_to_human` 工具本身）。summary 是用户不可见的内部字段，可以用精确系统标签：

```
Customer reports damaged package.
Shopify policy §6 (Damages, Defective, or Incorrect Items): contact within 48h with photos.
KB SOP (returns_sop.pdf): merchant requires photo + order number via support@...
```

人工坐席接手即知政策依据，不用再翻 KB。

## 冲突处理（KB SOP 与 Shopify policy 内容冲突时）

"KB 优先"规则过于绝对会带来风险：商家 3 个月前上传了退货 SOP（说 30 天），上周在 Shopify 后台更新了政策（改为 14 天），按"KB 优先"回答 30 天，给客户错误信息。

**处理规则**：
- 若两者内容**一致或互补** → KB 优先，Shopify policy 作补充
- 若两者**明显冲突**（如退货窗口、运费承担责任、时效数字不同）：
  - 不替商家做决定
  - 在回复中并列两个来源："根据我们店的退货处理流程，退货窗口为 30 天；同时我们的退货政策页面显示为 14 天。建议联系人工客服确认最新规则。"
  - 主动 transfer_to_human，summary 注明冲突点，让坐席裁决
- LLM 判断"明显冲突"的标准：数字、时效、责任归属、流程步骤不一致

## 实施前验证门槛（Blocker）

P0 实施前必须先完成以下验证，否则方案有重大风险。

### Blocker 1：验证 LLM 是否真能并行调用两个工具

**风险**：如果 Gemini 3.5 Flash 不在同一 generation 里调两个工具，方案退化为串行 fallback，场景 3（双源都有）下 LLM 拿到 Shopify policy 后可能认为"已答完"就不再调 KB，KB SOP 被漏掉。

**验证方式**：
1. 临时在 prompt 里加 "MUST call both policy_query and knowledge_search in the same turn"
2. 用 "my package is damaged" 跑一次真实 query
3. 检查 trace：ServiceAgent 的第一个 generation span 的 output 是否包含 2 个 tool_call（policy_query + knowledge_search）

**降级路径**：如果 LLM 串行调用且无法通过 prompt 强制并行：
- 改 prompt 为"先调 knowledge_search，再调 policy_query"（KB 优先序），让 LLM 至少不会因为 Shopify policy 满足就跳过 KB
- 或重新评估聚合工具路线（`query_policy` 内部 fan-out），牺牲 LLM 可见性换确定性

**✅ 验证结果（2026-07-08，test 环境）**：通过。用 `shop_name=djtzt9-2y` 发送 "my package is damaged"，SSE 流中 `policy_query` 和 `knowledge_search` 的 `tool_call` 事件几乎同时触发，确认 LLM 在同一轮并行调用了两个工具。降级路径不需要触发。两个工具在测试环境因 shop registry / KB 数据缺失都返回了空，但 LLM 按矩阵 Step 3 的 "两者皆空" 分支正确 fallback 到 `transfer_to_human`。

### Blocker 2：核实 Shopify REST 是否返回 cancellation policy

**风险**：Shopify 的 purchase options cancellation policy 可能不在 `/policies.json` 里，而在 GraphQL `shop.subscriptionPolicies` 或其他端点。盲目加 `POLICY_MAP` 映射可能返回空，LLM 误以为"商家未配置"。

**验证方式**：
1. 用一个真实 shop 的 access token 调 `GET /admin/api/2024-10/policies.json`
2. 检查返回的 policies 列表是否包含 cancellation / purchase_options / subscriber 相关 handle
3. 如果不包含，需要改用 GraphQL 查询 `shop { refundPolicy, shippingPolicy, subscriberPolicy }` 等——这是独立子任务，应从 P1 拆出来作为前置依赖

**✅ 验证结果（2026-07-08，prod traces 聚合）**：通过。从 prod `traces.jsonl` 聚合所有 `policy_query` 输出，发现 Shopify REST `/policies.json` 确实返回 cancellation policy，**handle 是 `subscription-policy`**（不是预想的 `subscriberPolicy` 或 `cancellation-policy`），标题多为 "Cancellations" 或 "Subscription policy"。不需要 GraphQL 改造。已把以下映射补进 `POLICY_MAP`：`cancellation` / `subscription` / `subscriber` / `purchase_options` → `subscription-policy`。

观察到的所有 policy handle 分布（4318 条 traces 聚合）：
- `shipping-policy` × 263
- `refund-policy` × 216
- `privacy-policy` × 143
- `terms-of-service` × 130
- `contact-information` × 118
- `legal-notice` × 35
- `terms-of-sale` × 7
- `subscription-policy` × 1（极少数商家配置）

`subscription-policy` 出现频率极低，说明大部分商家未在 Shopify 后台配置 cancellation policy——这恰好印证了 §四种场景中场景 2（Shopify 未配置 + KB 有 SOP）和场景 4（两者皆空）是常见情况，并行调用策略是必要的。

### Blocker 3：源归因措辞与 `ROLE_BOUNDARY_BLOCK` 的一致性

**风险**：让 LLM 说 "根据我们的退货政策 [Shopify admin]..."，但 `src/agent_core/guardrails.py:282-290` 的 `ROLE_BOUNDARY_BLOCK` 明确禁止暴露工具名、内部实现。说 "[Shopify admin]" 算不算泄露？边界模糊。

**已修复**：本方案的 §1 Step 5 已改为用户视角措辞（"根据我们的退货政策..."），不提 Shopify / policy_query / knowledge_search / 知识库。精确系统标签（[Shopify admin] / [KB: filename]）只用于 `transfer_to_human` 的 summary（用户不可见）。实施时需确认这一措辞确实不触发 guardrail。

### Blocker 4：KB 优先规则细化

**已修复**：本方案的 §冲突处理 已将"KB 优先"细化为"一致/互补时 KB 优先，明显冲突时并列 + 转人工"。

## 中等风险（实施时一并处理）

### M1：并行调用的 token 浪费

商家只在 Shopify 配政策、KB 没传 SOP 时（大概率是多数店铺的现状），每次政策问题都白调一次 `knowledge_search` 返回 "No results"，浪费一轮 RAG 检索 + 把空结果塞进 context。

**处理**：可接受。如果实测 token 成本显著，后续可加一个轻量预判：policy_query 命中且内容充足时，prompt 允许 LLM 跳过 knowledge_search（但这又破坏了"强制并行"，需要权衡）。

### M2：KB 检索命中"附带提及"而非 SOP

KB 里有产品手册说"return the product to its original packaging"（拆箱步骤里的"放回原包装"），`knowledge_search` 用 "return refund damaged package procedure" 检索可能命中这句无关内容，LLM 误当退货 SOP 引用。

**已修复**：静态规则已加 "verify the chunk is actually a procedure/policy statement, not an incidental mention"。

### M3：`no_refund_return_promises` guardrail 未升级

上一轮 trace 中 agent 说"免运费"没触发 guardrail。本方案让 agent 读 KB SOP——如果 KB SOP 真的说"免运费"，agent 引用是合法的；如果 KB 没说，agent 仍可能胡说。guardrail 无法区分这两种情况。

**处理**：列为 P2（可选）。新规则："refund/return/shipping fee promises are only allowed if directly supported by cited policy_query or knowledge_search content; otherwise must be hedged." 这需要改 guardrail 实现，不只是 prompt。**暂不实施**，待观察 P0/P1 后的 trace 是否仍有此问题。

### M4：错误与未配置没区分

`policy_query` 报错（如 refresh_token bug）和"商家未配置"都返回某种文本，但语义不同。报错时应该重试或直接走 KB，未配置时走 KB 是正常路径。

**已修复**：`policy_query` 改为返回 `"ERROR: ..."`，矩阵 Step 3 加了一条 "policy_query 返回 ERROR → 不当作'未配置'，直接用 KB"。

### M5：多政策问题未定义

用户问"怎么退货，运费多少？"跨 return + shipping。矩阵没说是否调两次 `policy_query` + 一次 `knowledge_search`。

**已修复**：Step 1 加了 "跨多个类型 → 对每个类型分别调 policy_query，knowledge_search 用合并查询"。

## 实施清单（按优先级）

| 优先级 | 改动 | 文件 | 验收标准 | 工作量 |
|---|---|---|---|---|
| P0 | `SERVICE_ROUTINE` 政策矩阵改写（无 Step 4 KB 深入） | `src/agent_core/service_agent.py:46-50` | trace 中政策类问题 ServiceAgent 同轮调 2 个工具 | ~25 行 prompt |
| P0 | 静态规则补充（强制并行 + KB chunk 校验） | `src/agent_core/service_agent.py:105-112` | 同上 | ~7 行 |
| P1 | `policy_query` HTML 清理 + ERROR/未配置区分 + cancellation 映射 | `src/tools/service/policy_query.py` | 单元测试：真实 Shopify response → 纯文本保留分节；未配置返回明确信号；报错返回 ERROR | ~25 行 |
| P2 | `knowledge_search` 描述校准 | `src/tools/knowledge_search.py` | 描述包含 business SOPs + 并行调用引导 | ~5 行 |
| P2 | `transfer_to_human` summary 增强（prompt 引导） | `src/agent_core/service_agent.py` | trace 中 transfer_to_human 的 summary 含政策来源 | ~5 行 |

**前置依赖**：P1 的 cancellation 映射必须先通过 §Blocker 2 的核实。如果 Shopify REST 不返回 cancellation policy，P1 需要拆出 GraphQL 改造子任务。

**零新增工具**，零基础设施改动，全部是 prompt + 现有工具调整。

## 验证方式

实施后用同一 query "my package is damaged" 重跑 trace，检查：

1. ServiceAgent 是否在同一轮触发了 `policy_query` + `knowledge_search` 两个 function span（验证 Blocker 1）
2. 若 KB 有内容，回复是否注明了"根据我们店上传的..."（用户视角措辞）
3. 若 KB 无内容，回复是否引用了 Shopify policy 的具体节（如 §6）
4. `transfer_to_human` 的 summary 是否附带了政策来源（精确系统标签）
5. 回复中不出现 [Shopify admin] / [KB: filename] / "knowledge_search" / "policy_query" 等系统标签
6. 若 KB 与 Shopify policy 冲突，是否并列两源 + 主动转人工

如果第 1 项未通过，触发 §Blocker 1 的降级路径。

## 后续扩展（待 `list_knowledge_files` / `read_knowledge_document` 工具就绪后）

在政策矩阵中补回 Step 4：
```
Step 4 — KB 切片不足时深入
  → list_knowledge_files 看商家上传了哪些文档
  → read_knowledge_document(file_name=<从 KB hit 拿到的文件名>) 读完整 SOP
```
原 Step 4/5 顺延为 Step 5/6。同时在 ServiceAgent 的 `base_tools` 中注册这两个工具：
```python
from src.tools.list_knowledge_files import list_knowledge_files
from src.tools.read_knowledge_document import read_knowledge_document

base_tools = [
    order_query, shipping_query, return_query, policy_query,
    knowledge_search, list_knowledge_files, read_knowledge_document,
    transfer_to_human,
]
```

## 方案对比

| 路线 | 评价 |
|---|---|
| 纯 prompt 改动（不调 KB） | ❌ 解决不了商家把 SOP 只传 KB 的场景 |
| 聚合 `query_policy_or_sop` 单工具 | ❌ 丢失 Shopify/KB 边界，合并逻辑复杂，KB 查询僵硬；仅在 Blocker 1 验证失败时作为降级方案 |
| **并行调用 + 源优先级 + 源归因**（本方案） | ✅ 保留专用工具边界；LLM 看到两个原始来源；空源自然降级；可溯源；最小代码改动 |
| 把 Shopify 政策也灌进 ES | ❌ 政策实时性丢失；Shopify 政策变更要重灌；多源混淆 |
