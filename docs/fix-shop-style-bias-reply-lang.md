# Shop Communication Style 偏置导致 reply_lang 指令失效

> 状态：待修复
> 发现日期：2026-08-05
> 影响范围：所有 `communication_style` / `persona` 含非英文文本的 shop，在英文 query 场景下回复语言异常

## 现象

shop = `ct5yig-dt`（CYVIO 摄像头店），session `5zS0m7zPghZ7rRF`，连续 3 轮英文 query：

| 时间 | 用户消息 | `reply_lang` 决策 | 实际回复语言 |
|---|---|---|---|
| 06:55:02 | "I bought a indoor 2.4/5GHz Wifi PT cAMERA. How to turn the ten(10)" | en (llm+lingua_agree, conf 0.79) | **中文** ❌ |
| 06:55:35 | "What are your customer support hours?" | en (llm+lingua_agree, conf 0.54) | 英文 ✅（FAQ 复读） |
| 07:00:26 | "How to turn off 10 minute camera time." | en (llm+lingua_agree, conf 0.26) | **中文** ❌ |

`done` 事件回传的 `reply_lang=en`，前端按英文处理；但 LLM 输出却是中文，用户体验上前端标记与内容语言不一致。

## 根因

### 1. shop 配置中含强中文信号

`chatbot_settings` 表中 `ct5yig-dt` 的两个字段：

- `communication_style`：纯中文（"简洁高效…专业热情…品牌一致…转化引导…共情策略"）
- `persona`：英文为主，但混入大量中文短语（"自动分流系统"、"售前用户"、"售后用户"、"高级技术用户"等）
- `preset_questions`：纯英文

### 2. prompt 组装顺序让 shop 文案盖过 reply_lang 指令

`src/agent_core/service_agent.py:178-205` 的组装顺序：

```
RECOMMENDED_PROMPT_PREFIX
persona_block                 ← 中英混合
## Communication Style        ← 全中文（强 bias）
faq_block                     ← 英文
SERVICE_ROUTINE               ← 英文
ROLE_BOUNDARY_BLOCK
static_rules                  ← 英文，含 reply_lang 不对称约束
## User Profile: ...
# REPLY LANGUAGE (THIS TURN)  ← "You MUST reply in English"
## Order ID: ...
```

`reply_lang_directive` 被夹在 `User Profile` 与 `Order ID` 之间，不是 prompt 末尾；注意力权重被前面整段中文 `Communication Style` 稀释。

### 3. static_rules 的不对称约束

`service_agent.py:124`：

> "When reply_lang is NOT English, do NOT use English transitional phrases like 'Let me check your order...' — translate them into the reply language."

只规定了"reply_lang 非 English 时不要用英文过渡句"，**没有反向约束**"reply_lang IS English 时不要用中文过渡句"。LLM 可能解读为"英文是默认，只有偏离英文才需要翻译"。

### 4. 模型能力

`LLM_PRIMARY_MODEL = gemini-3.5-flash` 指令跟随能力弱，抗不住 prompt 内强中文 bias。更强模型（Gemini-3.5-Pro / GPT-4o）大概率能抗住。

### 5. 第 2 轮的"FAQ 复读"印证

第 2 轮回复英文不是因为模型遵守了 `reply_lang=en`，而是因为 `preset_questions` 命中了 "What are your customer support hours?"，LLM 直接复读 FAQ answer（本身就是英文）。一旦需要从零生成（pre-tool 过渡句、综合 tool result 的最终回复），中文 `Communication Style` 立刻把模型拉向中文。

第 1 轮是 session 首轮、无历史，仍然中文 → 排除"历史污染"作为主因，**bias 来自 prompt 自身**。

## 影响评估

- **触发条件**：shop 的 `communication_style` 或 `persona` 含非 `reply_lang` 语言文本，且 LLM 需要从零生成内容（非 FAQ 复读）
- **当前触发面**：所有非英文 `communication_style` 的 shop，在英文 query 下都会复现
- **影响等级**：中。功能不挂，但前端 `reply_lang` 标记与实际内容语言不一致，且对英文用户友好度差

## 修复方向

按代价从低到高：

### 方案 A：运营侧（零代码改动）

把 `ct5yig-dt` 的 `communication_style` 翻译成英文，或改成中性表述。

- 优点：立刻可验证，无回归风险
- 缺点：治标不治本，新 shop 仍可能配置非英文文案

### 方案 B：调整 prompt 结构（推荐）

`src/agent_core/service_agent.py`：

1. 把 `reply_lang_directive` 移到 prompt **最末尾**（Order ID 之后），提升注意力权重
2. 加上反向约束："When reply_lang IS English, do NOT use Chinese (or other non-English) transitional phrases — translate them to English."
3. 同步修改 `sales_agent.py` 中对应的不对称约束

- 优点：对所有 shop 通用，无运营依赖
- 缺点：仍依赖模型指令跟随能力，弱模型可能再次被带偏

### 方案 C：shop 文案语言对齐

在 `service_agent_instructions` 注入 `communication_style` / `persona` 前，检测其主语言；若与 `ctx.reply_lang` 不一致，则：
- 翻译为 `reply_lang`（引入翻译依赖）
- 或跳过注入，仅用 `persona` 的英文部分

- 优点：从源头消除 bias
- 缺点：需要翻译能力，且 shop 文案语义可能因翻译失真

### 方案 D：output guardrail 兜底

加一个轻量 output guardrail，检测 `reply_lang` 与实际回复主语言不一致时：
- 重试（在 prompt 中加更强约束）
- 或重写（调用 LLM 翻译）

- 优点：兜底，覆盖所有漏网 case
- 缺点：增加延迟和成本；多一次 LLM 调用

### 推荐组合

**方案 A（立即）+ 方案 B（短期）**：

- A 立刻缓解 `ct5yig-dt` 线上问题
- B 在代码层固化约束，防止新 shop 复现

方案 D 作为中长期兜底，待 B 上线后观察是否仍有漏网再决定。

## 验证方法

1. 单测：构造 `communication_style` 为中文、`reply_lang=en` 的 ctx，跑 ServiceAgent，断言回复主语言为英文
2. 灰度：先在 `ct5yig-dt` 上跑 3 轮原 query，确认修复
3. 回归：对中文 query、日文 query 等 reply_lang 非 en 场景验证未引入新问题

## 相关文件

- `src/agent_core/service_agent.py:124, 178-205` — prompt 组装与 reply_lang 注入
- `src/agent_core/sales_agent.py:166, 253-264` — 同样模式，需同步修改
- `src/agent_core/lang_resolver.py` — reply_lang 决策逻辑（本问题中决策正确，无需改）
- `src/api/app.py:846-862` — reply_lang 调用点（决策正确，无需改）
- 网关表 `chatbot_settings.persona` / `communication_style` — shop 文案来源

## 线上证据

- 服务：prod `your-prod-server`
- session：`5zS0m7zPghZ7rRF`
- trace_id：
  - `trace_98517c08ad0e44108d51a6e56e9d23f5`（06:55:02）
  - `trace_08fab13696f542c6b8e391d3aa838b93`（06:55:35）
  - `trace_aca55e537ff24f54a6e42e4dd0b80efd`（07:00:26）
- 日志：`trace_detail.log`、`sse_out.log`、`run.log`
