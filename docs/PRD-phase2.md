# AI Sales Agent 二期产品需求文档（PRD v2）

> 范围：在一期已交付能力（4-Agent 体系 + EventAnalysis 决策/执行分离 + Email/SiteMessage 双通道 + HITL 审批 + 用户画像基础）之上，补齐《【WIP】Sales Agent AI 技术能力需求》中要求但尚未实现的 **7 类 Outreach Card、SMS、对内主动汇报、店铺级风险监控、P0/P1/P2 频控、信息资产沉淀、Agent 辅助 Onboarding、长期记忆** 等能力。
>
> 编写日期：2026-07-13　负责人：田鑫　状态：Draft　最近更新：2026-07-29（补齐按角色分工矩阵 + 校对代码现状）
>
> 对齐对象：后端/算法（田鑫）、前端、设计 —— 每个模块均含「分工」小节，并在 §4 给出总览矩阵。

---

## 0. 事件 & 动作契约（与前端约定）

> 来源：`docs/Sals_Agent_Event_&_Action_List.docx`。本节是二期所有模块的"通用词汇表"，EventAnalysisAgent 输入、Action 输出、Dashboard 统计、前端埋点均以此为准。

### 0.1 Event（消费侧行为，Agent 观察输入）

| event_name                         | 定义                   | event_source | 关键参数                                    |
| ---------------------------------- | -------------------- | ------------ | --------------------------------------- |
| `page_viewed`                      | 页面浏览                 | shopify      | page_url, page_type                     |
| `product_viewed`                   | 商详页浏览                | shopify      | product_id, variant_id, price           |
| `collection_viewed`                | collection 页面展示      | shopify      | collection_id                           |
| `search_submitted`                 | 搜索提交                 | shopify      | query, result_count                     |
| `product_added_to_cart`            | 加购                   | shopify      | product_id, variant_id, quantity, price |
| `checkout_started`                 | 发起结算                 | shopify      | cart_token, total_price                 |
| `checkout_completed`               | 完成结算                 | shopify      | order_id, total_price                   |
| `checkout_address_info_submitted`  | 提交收货地址               | shopify      | address_city, address_country           |
| `checkout_contact_info_submitted`  | 提交联系信息               | shopify      | email, phone                            |
| `checkout_shipping_info_submitted` | 选定运送方式               | shopify      | shipping_rate_name                      |
| `payment_info_submitted`           | 提交支付信息               | shopify      | payment_method                          |
| `cart_viewed`                      | 购物车页展示               | shopify      | cart_token, line_items                  |
| `product_removed_from_cart`        | 移除购物车                | shopify      | product_id, variant_id                  |
| `page_dwell`                       | 页面停留达阈值              | default      | page_type, dwell_sec                    |
| `scroll_depth`                     | 滚动深度达阈值              | default      | page_type, depth_pct                    |
| `rage_click`                       | 连续快速点击               | default      | page_type, count                        |
| `browser_tab_switch`               | 切换/最小化 tab           | default      | page_type                               |
| `click_chatbot`                    | 点击 Chatbot 入口        | default      | entry_point                             |
| `click_shipping`                   | 点击物流政策              | default      | page_url                                |
| `outreach_card_click`              | 用户与 Outreach Card 交互 | default      | click_type, action_id                   |
| `outreach_card_click.click_main_button` | 点击卡片主 CTA       | default      | action_id                               |
| `outreach_card_click.add_to_cart`       | 点击加购 icon      | default      | action_id, product_id                   |
| `outreach_card_click.visit_cart_page`   | 点击购物车 icon     | default      | action_id                               |
| `outreach_card_click.card_info_submit` | 提交个人信息（抽奖/反馈卡） | default      | action_id, name, email, phone           |

> `outreach_card_click` 是前端回传事件，子动作严格使用上表枚举，禁止自定义。

### 0.2 Action（正式执行输出）

二期 `action_type` 收敛为 5 类（与一期 `email` / `site_message` 兼容保留）：

| action_type          | card_type / msg_type                                       | 中文名         | 执行载体                                  |
| -------------------- | ---------------------------------------------------------- | ----------- | ------------------------------------- |
| `outreach_card_show` | `coupon` / `product_recommendation` / `customer_conversation` / `countdown` / `cart_payment_reminder` / `feedback_reward` / `free_shipping` | 7 类前端弹窗卡    | gateway → `action_broadcaster` SSE 推送 |
| `chatbot_msg`        | —                                                          | 消费者侧 Chatbot 主动消息 | gateway → Chatbot SSE                  |
| `boss_msg`           | `authorization_request` / `action_report` / `risk_alert`   | 面向 Boss 的汇报 | gateway → 商家 Chatbot / Email / SMS    |
| `event_email`        | —                                                          | 邮件          | gateway → SMTP                         |
| `event_sms`          | —                                                          | 短信          | gateway → Twilio                       |

### 0.3 AuthorizationRequest（gateway 内部审批工作流对象）

详见 §2 模块 B2。`authorization_request` 表承载审批状态机（pending / approved / approved_with_modification / rejected / rejected_by_guardrail / expired），通过 `boss_msg_action_id` 关联到面向 Boss 的 Action，通过 `final_action_id` 关联到审批通过后创建的面向消费者的 Action。

### 0.4 关键映射规则

- `outreach_card_show` 必带 `card_type`；`boss_msg` 必带 `msg_type`
- 旧 `site_message` 在二期等价于 `chatbot_msg`，gateway 做兼容映射
- 所有 `outreach_card_show` 在持久化时由 gateway 从 `CardTemplateConfig` 合并固定字段（Campaign 命名、文案池、Design、Targeting）
- AI 输出 action 的 `action_content.metadata.decision_basis` 必填 `selected_offer_ids` / `selected_product_ids` / `selected_risk_signal_types` / `rationale`

---

## 0.5 一期已交付能力盘点（baseline，2026-07-29 校对代码确认）

| 模块         | 已实现                                                                                                                                                                                                                                                                                                        | 关键文件                                                                                | 二期缺口                                          |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- | --------------------------------------------- |
| Agent 编排   | Intent Router（regex + LLM 3 类）、SalesAgent（6 阶段购物流）、ServiceAgent（售后工具集）、EventAnalysisAgent（事件流分析 + 结构化输出 `EventAnalysisOutput`）                                                                                                                                                                                        | `src/agent_core/*.py`                                                               | 无 StoreManager / AuthorizationAgent / BriefingAgent / StoreRiskDiagnose Agent |
| 决策/执行分离    | EventAnalysisAgent 仅产出决策，gateway 持久化 + 执行；当前 `action_type` 仅 `email` / `site_message` 两类                                                                                                                                                                                                                  | `src/agent_core/event_analysis_agent.py`、`src/gateway/routers/event.py`             | 5 类 action_type + 7 类 card_type               |
| Action 通道  | `email`（SMTP）、`site_message`（SSE 推送到访客浏览器）                                                                                                                                                                                                                                                                 | `src/gateway/external/email_sender.py`、`src/gateway/services/action_broadcaster.py` | SMS 通道、7 类 Outreach Card 模板                   |
| HITL 审批    | risk_level=low 自动执行；high 进 `pending_approval`，商家通过 `/actions/{id}/approve\|reject` 处理                                                                                                                                                                                                                       | `src/gateway/routers/event.py`                                                      | 「主动授权请求」反向流程（B2）                             |
| 频控         | **未实现**（产品文档要求的 30 分钟冷却 + 2 次关闭静默 + P0/P1/P2 优先级均缺）                                                                                                                                                                                                                                                       | —                                                                                   | 整套频控基础设施（模块 D）                                |
| 三重验证器      | **未实现**（产品文档提到的 StatusValidator / RiskControlValidator / ProfitInventoryValidator 在代码中不存在）                                                                                                                                                                                                                  | —                                                                                   | 在 action dispatcher 入口补齐                      |
| 工具集        | product_search / best_seller / add_to_cart / checkout / view_cart / discount_query / bundle_query / review_query / payment_methods_query / knowledge_search / order_query / shipping_query / return_query / policy_query / transfer_to_human / update_user_profile / get_customer_outreach_history / event_analysis(get_customer_interactions, get_user_profile, get_product_info) | `src/tools/`                                                                        | 模块 A0 DecisionContext 构建工具、频控工具、playbook、insight 工具、parse_boss_reply |
| 用户画像       | SQLite 存储（`user_profiles` 表，JSON blob），`update_user_profile` 工具按字段 merge；EventAnalysis 流程预加载                                                                                                                                                                                                       | `src/external/user_profile_store.py`                                                | 结构化长期记忆（模块 H）                                 |
| 商家侧 Dashboard | 实时 metrics（SSE）、pre-aggregated dashboard、outreach 列表、product card 印记统计、转化漏斗                                                                                                                                                                                                                              | `src/gateway/routers/metrics.py`、`dashboard.py`                                     | 卡片效果分桶（card_type × click_type）、简报页、成就页、授权页     |
| Shopify 集成 | OAuth、products/orders/carts/checkouts webhook、Storefront + Admin API                                                                                                                                                                                                                                     | `src/gateway/routers/auth.py`、`src/api/app.py`、`src/external/shopify_client.py`     | 自定义 event 配置界面（模块 G）                          |
| 多语种        | lang_resolver + 翻译表                                                                                                                                                                                                                                                                                       | `src/agent_core/lang_resolver.py`、`src/external/lang.py`                            | 7 类卡片文案池多语种扩展                                 |
| 前端         | Shopify App Bridge、sales-value / service-value 页面、Chatbot 入口                                                                                                                                                                                                                                           | `frontend/app/routes/`                                                              | 7 类卡片组件、简报页、成就页、授权页、Onboarding 向导             |

> 一期定位为"消费侧 AI 销售 + 事件驱动决策 MVP"。二期聚焦文档要求的**商家侧感知、卡片体系、风险监控、资产沉淀、Onboarding、长期记忆**。

---

## 1. 二期目标

围绕《WIP》文档第 2 节"Agent 4 大目标"和第 3 节"7 类 Outreach Card"，把系统从"会发邮件/站内消息的 AI"升级为**「会主动汇报、会按场景选卡片、会看店铺风险、会沉淀资产、会自助安装的 AI 店长」**。

### 1.1 北极星指标

- 商家 DAU / 周活跃商家数（衡量"伙伴感"是否成立）
- AI 主动触达 → 商家查看率（衡量简报/通知是否被打开）
- Outreach Card 弹出 → 转化率（按卡片类型分桶）
- 商家自助 Onboarding 完成率（建站平台商家接入时长 P50）

### 1.2 不做的事（明确排除）

- 不做 Live Chat 全功能 IM（继续走 handoff 给商家的人工渠道）
- 不做站外广告投放优化（只接收 UTM 信号）
- 不做"AI 自动生图"（商品图来自店铺素材）

---

## 2. 功能模块拆解

> 每个模块均含「分工」小节，标注 **后端·算法 / 前端 / 设计** 各自交付物。

### 模块 A：Outreach Card 体系扩展（7 类模板）

**现状差距**：当前 `SiteMessageContent` 仅有 `title/body/cta_url`，无卡片类型区分；前端只有通用渲染；后端无 Campaign / Design / Targeting 配置；AI 决策点未结构化。

**目标**：`outreach_card_show` action 携带 7 类 `card_type`，AI 决策"时机 + card_type + 内容"，后端补齐 Campaign 命名 / 文案池 / Design / Targeting。email 走 `event_email`，sms 走 `event_sms`，纯文本主动消息走 `chatbot_msg`。

#### A0. AI 决策上下文输入（DecisionContext）

**目标**：引入轻量统一的 `DecisionContext`。gateway / 上游服务在调用 AI 前，先聚合商品候选池、优惠候选池、商家策略和经营策略；AI 仅在候选范围内做选择、排序、解释和文案生成。

##### A0.1 Schema

```json
DecisionContext {
  shop_context: { shop_name, timezone, currency },
  merchant_policy_context: {
    manager_instruction: str | null,
    enabled_channels: { chatbot, outreach_card, email, sms },
    discount_guardrails: { max_percent_off, allow_free_shipping, allow_stack_discount },
    blocked_action_types: list[str],
    primary_goal: "gmv" | "aov" | "inventory_clearance" | "new_customer_acquisition" | "retention" | null
  },
  product_context: {
    current_products: list[ProductCandidate],
    candidate_products: list[ProductCandidate],
    substitution_candidates: list[ProductCandidate],
    low_stock_threshold: int | null
  },
  offer_context: { eligible_offers: list[OfferCandidate] },
  strategy_context: {
    active_campaigns: list[dict],
    featured_product_ids: list[str],
    target_category_ids: list[str],
    today_goal_gmv: number | null,
    today_gmv_progress: number | null
  },
  memory_summary: dict | null,
  session_summary: dict | null,
  frequency_control_summary: dict | null
}
```

##### A0.2 ProductCandidate

```json
ProductCandidate {
  product_id, variant_id, title, category_id, price, compare_at_price,
  is_best_seller, is_featured, inventory_quantity, low_stock, in_stock,
  preorder_available, back_in_stock_supported, recommendation_reason_tags
}
```

##### A0.3 OfferCandidate

```json
OfferCandidate {
  offer_id, offer_type: "percent_off" | "amount_off" | "free_shipping",
  code, value, min_order_amount,
  applies_to_product_ids, applies_to_category_ids,
  stackable, expires_at,
  channel_limits: { outreach_card, email, sms }
}
```

##### A0.4 职责边界

- gateway / 上游服务负责生成 `DecisionContext`；AI 不直接查询原始业务表
- AI 不直接发明 coupon、商品或库存动作
- AI 只能从 `candidate_products` / `substitution_candidates` / `eligible_offers` 中选择
- AI 可自由生成文案、触达理由和建议摘要，但执行对象必须来自上下文候选池

##### A0.5 决策依据元数据（DecisionBasis）

所有 AI 产出的 `ActionDraft` 均应携带轻量"决策依据元数据"，落在 `action_content.metadata.decision_basis`：

```json
DecisionBasis {
  selected_offer_ids: list[str],
  selected_product_ids: list[str],
  selected_risk_signal_types: list[str],
  rationale: str
}
```

#### A1. action_type × card_type 二维枚举

| action_type          | card_type                | 中文名       | 触发场景              | AI 决策点                                          | 后端固定                                                    |
| -------------------- | ------------------------ | --------- | ----------------- | --------------------------------------------- | ------------------------------------------------------- |
| `outreach_card_show` | `coupon`                 | 优惠券消息     | 犹豫/准备离开           | 时机、卡片样式（direct/spin/grid9/scratch）、选 offer、触达理由 | Campaign name、10 组文案池（多语种）、Collect name+email、Design、Targeting |
| `outreach_card_show` | `product_recommendation` | 商品推荐卡     | 已加购/品类偏好/售罄       | 时机、选商品、推荐理由                                   | Campaign name、文案池、Button、商品池、Design、Targeting         |
| `outreach_card_show` | `customer_conversation`  | 智能客服沟通    | 长停留/反复滚动/查政策/特殊属性 | 时机、纯文本内容（一期不支持图片/视频）                          | Campaign name、Button、Design、Targeting                   |
| `outreach_card_show` | `countdown`              | 活动倒计时卡    | 高意向 PDP、已加购、大促    | 时机、倒计时文案（AI 构造）                               | 倒计时类型、Design、Targeting                                 |
| `outreach_card_show` | `cart_payment_reminder`  | 未付费提醒     | 加购未结算/提交未支付       | 无 AI 决策                                       | 弹出规则（金额阈值 / 提交未结算）、Design                              |
| `outreach_card_show` | `feedback_reward`        | 反馈奖励卡     | 支付完成、高价值访客离店      | 时机、问卷内容                                       | Design、Targeting                                       |
| `outreach_card_show` | `free_shipping`          | 包邮提醒卡     | 金额达基准线            | 仅在存在可用 free_shipping offer 且满足门槛时决定是否触达         | 客单价基准线、Design                                          |
| `chatbot_msg`        | —                        | 消费者 Chatbot 主动消息 | 用户已打开 Chatbot、需追加引导 | 时机、文本内容                                       | —                                                       |
| `boss_msg`           | `authorization_request`  | 主动授权请求    | 模块 B 5 个授权场景命中    | request_message、proposed_action、deadline_sec  | 一键按钮 / 自然语言回复入口                                         |
| `boss_msg`           | `action_report`          | 拦截战报 / 失败复盘 | action 执行后转化结果确认   | 战报文案、聚合 action_id 列表                          | 30 分钟同 shop 聚合规则                                       |
| `boss_msg`           | `risk_alert`             | P0 风险告警   | 模块 C 命中 P0 事件     | 风险诊断 + 建议方案                                   | 四路齐发（强弹窗 + 短信 + 邮件 + Chatbot）                          |
| `event_email`        | —                        | 邮件        | 离站、长期未回访          | 发送时间、邮件内容                                     | 发件人/收件人                                                |
| `event_sms`          | —                        | 短信        | 离站、加购未付、降价        | 发送时间、短信内容                                     | 发件人/收件人                                                |

#### A2. 数据模型变更

- `SiteMessageContent` 改为带 `card_type` 的判别联合，每个 card_type 对应一个具体 Content 子类（CouponContent、ProductRecommendationContent 等）
- 新增 `CardTemplateConfig` 表（shop 级别）：Campaign 命名规则、文案池、Design 配色、Targeting 默认值
- AI 产出 action 时只填"决策字段"，gateway 持久化前从 `CardTemplateConfig` 合并固定字段
- `action_content.metadata.decision_basis` 必填
- `actions` 表新增列：`parent_action_id`、`msg_type`、`card_type`

#### A3. 前端渲染与事件回传

- 7 类卡片组件 + 共用容器（右下角 popup，不自动消失）
- 大转盘/九宫格/刮刮乐用 CSS + Canvas 实现
- 卡片展示由后端 `outreach_card_show` action 下发，前端不再上报"展示 event"（展示已持久化为 action，analytics 从 action 表聚合）
- 用户交互时上报 `outreach_card_click` event，子动作严格使用契约枚举（`click_main_button` / `add_to_cart` / `visit_cart_page` / `card_info_submit`）
- 交互回传 endpoint：`POST /api/events/actions/{action_id}/feedback`

#### A4. 分工

| 角色      | 交付物                                                                                                                                                                                                  |
| ------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **后端·算法** | ① `DecisionContext` 构建工具集（build_decision_context、select_candidate_products、select_eligible_offers）<br>② EventAnalysisAgent 扩展 5 类 action_type + 7 类 card_type 输出<br>③ `CardTemplateConfig` 表 + CRUD API<br>④ `_execute_action` 增加 `outreach_card_show` / `event_sms` 分支<br>⑤ DecisionBasis 落库 |
| **前端**   | ① 7 类卡片组件（coupon 含 4 种交互样式：direct/spin/grid9/scratch）<br>② 共用卡片容器 + 关闭按钮 + 滑入动画<br>③ `outreach_card_click` 埋点上报<br>④ Chatbot 设置页扩展"文案池 + Design"两个 Tab<br>⑤ `POST /api/events/actions/{action_id}/feedback` 调用 |
| **设计**   | ① 7 类卡片视觉稿（含 4 种优惠券交互样式的动效设计）<br>② 卡片配色系统（店铺主题色 + 黑白兜底）<br>③ 关闭按钮、CTA 按钮、表单组件视觉规范<br>④ 多语种文案占位规范                                                   |

#### A5. 验收标准

- AI 在同一 event stream 下，能根据场景选择至少 3 种不同 card_type
- 7 类卡片在前端均能渲染、关闭、按契约回传 `outreach_card_click` 事件
- 商家在 Chatbot 设置页可配置文案池与 Design 主色
- Dashboard 能按 card_type × click_type 双维度聚合展示

---

### 模块 B：对内沟通汇报（Agent ↔ Boss）

**现状差距**：当前 Agent 不会主动向商家汇报；无晨间简报；无成就体系；无游戏化动效；**无"主动开口要授权"能力**——一期 HITL 是 Agent 决策完后等商家事后批准，而文档 6 个场景里 5 个是 Agent 在执行前主动开口要授权，这是反向流程，需单独设计。

#### B0. 4 类目标 × 6 场景映射

| 核心目标   | 场景       | 触发事件（契约）                                          | 汇报类型       |
| ------ | -------- | ------------------------------------------------- | ---------- |
| ① 营收增长 | A 运费挽回   | `page_dwell` > 2min on shipping policy + 高客单价      | 主动授权请求     |
| ① 营收增长 | A 拦截战报   | `outreach_card_click.click_main_button` → `checkout_completed` | Action 战报  |
| ② 风险监控 | A 支付链路预警 | 3× `payment_info_submitted` 无 `checkout_completed` | 主动授权请求（P0） |
| ② 风险监控 | B 库存流量错配 | `product_viewed` 激增 + 库存 ≤ 5                       | 主动授权请求（P0） |
| ① 营收增长 | A 大额弃购   | VIP `product_removed_from_cart` $500               | 主动授权请求     |
| ② 风险监控 | B 高频退货   | 同 SKU `product_removed_from_cart` × 3/天           | 主动授权请求     |

> 6 个场景里 5 个是"主动授权请求"，1 个是"Action 战报"。模块 B 的核心新增能力即这两类。

#### B1. 晨间简报（Daily Briefing）

> **定位**：晨间简报不是 AI 主动决策的 Action，而是一个**被动接口**——后端/上游调度方决定何时调用，接口只负责生成结构化简报内容并返回。是否推送给商家、通过哪个渠道推送，由调用方决定。

- **接口形态**：`POST /api/briefings/generate`（body: `shop_name`、`date_range`），返回结构化 `BriefingContent`（昨日访客数、成交单数、AI 拦截次数、今日建议、待审批 action 数）
- **数据源**：昨日 24h 的 EventAnalysis actions + Shopify orders + dashboard 聚合数据
- **生成**：新增 `briefing_service`（轻量 LLM 调用，非对话流，非 Agent 编排）
- **调用时机**：由上游调度方决定（如商家本地时区 9:00 的 cron 任务、商家上线时主动拉取、Dashboard 首屏请求等），系统本身不内置定时器
- **推送责任**：调用方拿到 `BriefingContent` 后，自行决定是否包装为 `boss_msg` 或 `event_email` 推送；本接口不直接产生 action 记录
- **频控**：由调用方在调用层做（如每日 1 次），接口本身不限制

**BriefingContent 结构**：

```json
BriefingContent {
  shop_name, date_range: { start_at, end_at, timezone },
  yesterday_summary: { visitors, orders, revenue, ai_interceptions },
  key_wins: list[str],
  key_losses: list[str],
  urgent_risks: list[str],
  pending_authorizations: list[dict],
  today_recommendations: list[str],
  growth_goal_progress: dict | null,
  tone_metadata: { persona: "executive_store_manager", address_as: "Boss" }
}
```

#### B2. 主动授权请求机制（Pre-action Authorization Request，核心新增）

**AI 店长对老板沟通能力拆分**：

- **EventAnalysisAgent**：只负责"消费者事件 → 是否需要触达 / 是否需要老板授权"的初判；命中授权场景时，仅产出 `boss_msg(msg_type=authorization_request)` 的 `ActionDraft`
- **AuthorizationAgent**：只负责"老板对某条授权请求的回复 → 最终是否执行 / 如何改写 proposed_action"；输入为单条 `authorization_request` 上下文 + 老板回复，输出与 EventAnalysisAgent **同构**的 `EventAnalysisOutput`
- **StoreManagerAgent**：负责以"AI 店长"身份和老板进行日常非审批类沟通，如"今天店里怎么了""你建议我主推哪款"。它**不直接执行消费者侧 Action**，只输出 `boss_msg` 回复、经营建议、可选 follow-up 草案；如老板在普通聊天中明确要求"现在就执行"，gateway 需显式转成一次新的事件分析或新的授权请求，不能直接复用聊天回复落消费者 Action。**它不持续持有全量店铺经营指标；涉及实时经营数据时按需调用 insight tools / data APIs 动态取数后再回答。**
- **briefing_service**：只负责被动生成晨间简报，不承接实时聊天

> 拆分原因：`authorization_request` 是**强约束工作流**，要求可审计、可复现、可落状态机；AI 店长与老板的日常经营沟通则是**开放式咨询流**。两者若共用一个入口，容易把普通建议误落成正式执行动作。

**与一期 HITL 的区别**：

- 一期 HITL：Agent 已产出 action → risk_level=high → 进 `pending_approval` 队列 → 商家事后批准
- 二期授权请求：Agent 产出 `boss_msg(msg_type=authorization_request)` 这个**面向 Boss 的 Action** → gateway 执行它（=推送给老板）并附带创建 `authorization_request` 工作流记录 → 老板反馈（同意/拒绝/修改）→ gateway 创建**面向消费者的 Action** 并执行。本质是"两个 Action 之间的因果链"，由 `authorization_request` 表承载中间的审批状态机。

**资源边界**：

- `boss_msg(msg_type=authorization_request)` Action：面向 Boss 的正式 Action，执行语义=把授权请求推送到商家 Chatbot。其 `action_content` 内嵌 `proposed_action`（审批通过后要执行的面向消费者的 Action 草案）
- `authorization_request` 记录：gateway 内部工作流对象，承载审批状态机。通过 `boss_msg_action_id` 外键关联到上述 boss_msg Action；通过 `final_action_id` 关联到审批通过后创建的面向消费者的 Action
- 面向消费者的 Action：老板批准后才创建并执行的 Action（如 coupon 卡、event_email、event_sms 等），通过 `parent_action_id` 指向那条 boss_msg Action

**AI → Gateway 返回契约（统一为 ActionDraft）**：

```
EventAnalysisOutput {
  analysis_summary : str
  actions          : list[ActionDraft]   # 0..N 条；空列表表示不动作
  skipped_reason   : str | null
}
```

Agent 永远只产出 `ActionDraft`，不再有 `result_type=authorization_request` 分支。"需要老板拍板"的场景，Agent 产出一条 `boss_msg(msg_type=authorization_request)` 的 ActionDraft，其 `action_content` 形如：

```
boss_msg(authorization_request) action_content = {
  scenario_type     : "shipping_save" | "payment_alert" | "stock_mismatch" | "cart_abandon" | "return_spike"
  request_message   : str
  proposed_action   : ActionDraft      # 审批通过后要执行的面向消费者的 Action
  deadline_sec      : int              # 默认 900
  priority          : "P0" | "P1" | "P2"
  trigger_event_ids : list[str]
}
```

**EventAnalysisAgent endpoint**（agent service 暴露给 gateway）：`POST /events/analyze`

```json
{
  "shop_name": "string",
  "customer_id": "string | null",
  "trigger_events": [
    { "event_id": "string", "event_name": "string",
      "event_source": "shopify | default | custom", "payload": {} }
  ],
  "decision_context": "DecisionContext"
}
```

response body：`EventAnalysisOutput { analysis_summary, actions: list[ActionDraft], skipped_reason }`

**Action / ActionDraft 契约**：

```
ActionDraft {
  action_type    : "chatbot_msg" | "boss_msg" | "event_email" | "event_sms" | "outreach_card_show"
  action_content : dict
  risk_level     : "low" | "high"
  trigger_events : list[str]
  # action_content.metadata.decision_basis = DecisionBasis
}

Action = ActionDraft + {
  action_id        : str
  parent_action_id : str | null   # 因果链：面向消费者的 Action 指向触发它的 boss_msg Action
  status           : "sent" | "delivered" | "failed"
  sent_at          : datetime | null
}
```

**AuthorizationRequest 持久化模型**（gateway 内部）：

```
auth_request_id        : uuid
shop_name              : str
customer_id            : str | None
boss_msg_action_id     : str              # 外键 → 那条 boss_msg(authorization_request) Action
trigger_event_ids      : list[str]
scenario_type          : str
request_message        : str
proposed_action_json   : dict             # 从 boss_msg Action 的 action_content.proposed_action 复制
priority               : str              # P0 / P1 / P2
status                 : pending / approved / approved_with_modification / rejected / rejected_by_guardrail / expired
response_source        : button / text / system_timeout | None
boss_decision          : approve / reject / modify | None
boss_reply_text        : str | None
modified_action_json   : dict | None
final_action_id        : str | None       # 审批通过后创建的面向消费者的 Action 的 action_id
reason                 : str | None
deadline_at            : datetime
created_at / resolved_at
```

**商家反馈契约**（按钮优先结构化，文本走 LLM 解析）：

- 商家点击 UI 按钮时，前端直接上传结构化 `decision`，避免无谓的 LLM 解析
- 商家输入自由文本时，仅上传 `reply_text`
- 按钮与文本的区别下沉到 AuthorizationAgent 内部处理，gateway 不感知

**反馈处理入口**（gateway HTTP）：`POST /api/authorization-requests/{id}/responses`

```
{
  decision?: "approve" | "reject" | "modify",
  reply_text?: string,
  modified_action?: ActionDraft,
  source: "button" | "text"
}
```

约束：

- `source=button` 时必须带 `decision`
- `decision=modify` 时，前端可直接提交 `modified_action`；若仅有 `reply_text`，则交给 AuthorizationAgent 产出完整 `modified_action`
- `source=text` 时至少带 `reply_text`

**AuthorizationAgent endpoint**（agent service 暴露给 gateway）：`POST /authorization/decide`

```json
{
  "boss_msg_action_id      : str,
  "boss_msg_action_content : dict,        # 含 proposed_action
  "decision_context        : DecisionContext,
  "boss_reply: {
    source         : "button" | "text",
    decision?      : "approve" | "reject" | "modify",
    reply_text?    : string,
    modified_action?: ActionDraft
  }
}
```

response body（与 EventAnalysisAgent 输出**完全同构**）：

```
EventAnalysisOutput {
  analysis_summary : str
  actions          : list[ActionDraft]   # 面向消费者的 Action；空=拒绝/guardrail 拒绝/无效
  skipped_reason   : str | null          # boss_rejected / guardrail_rejected / parse_failed
}
```

- **按钮场景**（source=button）：Agent 内部不调 LLM，直接根据 `decision` + `proposed_action` / `modified_action` 构造 `list[ActionDraft]`；`decision=reject` → 空 list + `skipped_reason="boss_rejected"`；`decision=modify` 且 `modified_action` 突破 guardrail → 空 list + `skipped_reason="guardrail_rejected"`
- **文本场景**（source=text）：Agent 内部调 LLM（`parse_boss_reply` 工具）解析 `reply_text`，产出 `list[ActionDraft]`；解析失败或突破 guardrail → 空 list + 对应 `skipped_reason`
- **guardrail 复检在 Agent 内部完成**：modify 突破护栏时直接输出空 list，gateway 不再做二次校验
- **所有修改必须受 `decision_context` 约束**：改写后的 Action 仍必须回到 `eligible_offers` / `candidate_products` / `enabled_channels` / `discount_guardrails` 等系统提供的可执行上下文中

> **为什么 modification 输出完整 action 而非 patch**：修改语义开放（如"换成 5% 折扣并加赠品"），规则 merge 复杂且易错。统一要求 Agent/LLM 输出完整 `final_action`，gateway 只做 schema 校验和落库。

> **为什么 AuthorizationAgent 输出与 EventAnalysisAgent 同构**：gateway 下游（持久化 + `_execute_action` + 战报触发）只有一套代码，不区分"消费者事件触发"还是"老板反馈触发"。`boss_ack_message`（回执给老板的"已执行/已拒绝"消息）不属于 AI 契约，由 gateway 根据 `list[ActionDraft]` 是否为空 + `skipped_reason` 套模板生成并 SSE 推给老板。

**StoreManagerAgent endpoint**（agent service 暴露给 gateway，非审批流）：`POST /store-manager/respond`

使用场景：老板主动追问经营建议、追问某条战报/风险告警、要求展开策略。**不用于**处理 `authorization_request` 的 approve / reject / modify。

```json
{
  "shop_name             : str,
  "boss_message          : str,
  "decision_context?     : DecisionContext,
  "conversation_history  : list[dict],
  "related_action_id?    : str,
  "related_context?      : {
    msg_type?             : "authorization_request" | "action_report" | "risk_alert" | "briefing",
    metrics_snapshot?     : dict,
    recent_actions?       : list[dict],
    pending_authorizations?: list[dict]
  },
  "available_tools?      : list[str]
}
```

response body：

```
StoreManagerResponse {
  reply_message        : str
  reply_type           : "answer" | "suggestion" | "clarification"
  suggested_followups  : list[str]
  referenced_action_ids: list[str]
  escalation_hint      : "none" | "needs_event_analysis" | "needs_authorization_request"
  draft_actions        : list[ActionDraft] | null
}
```

约束：

- `reply_message` 仅面向老板，不直接进入消费者执行链
- `draft_actions` 仅作为"建议中的草案"返回，不得直接 `_execute_action`
- `escalation_hint=needs_authorization_request` → gateway 重新创建一次新的授权请求链路
- `escalation_hint=needs_event_analysis` → gateway 显式调用 EventAnalysisAgent
- 涉及"今天/昨天/最近/转化/GMV/AOV/库存/风险/campaign/为什么刚才这么判断"等**事实型经营问题**，应优先调用工具拉取实时数据，不得仅凭会话上下文臆断
- 生成带数字的回答时，优先使用工具返回结果；无数据时应明确说明"当前未取到对应数据"

**StoreManagerAgent 动态取数原则**：

- **不引入常驻 `StoreInsightContext`**：`traffic_summary` / `conversion_summary` / `aov_summary` / `inventory_health` / `campaign_performance` / `anomaly_summary` / `top_opportunities` / `top_risks` 等都属于**高时效经营数据**，不应作为持续对话上下文常驻注入
- **按 query 触发 insight retrieval**：当老板的问题明确依赖经营事实时，再动态调用相关工具 / API
- **轻上下文 + 重工具**：默认只持有轻量上下文（店铺基础信息、店长指令、对话摘要、待处理授权简要状态、相关 action 引用）

**建议工具集合**（供 gateway / 上游服务提供）：

```json
get_store_traffic_summary(time_range)
get_conversion_summary(time_range)
get_aov_summary(time_range)
get_inventory_health(filters)
get_campaign_performance(time_range, campaign_ids?)
get_store_anomalies(time_range)
get_top_opportunities(time_range)
get_top_risks(time_range)
```

**执行链**：

1. EventAnalysisAgent 产出 `boss_msg(msg_type=authorization_request)` ActionDraft → gateway 创建该 boss_msg Action（status=sent），通过 SSE `authorization_request` 事件推送给老板 → 同时创建 `authorization_request` 记录（status=pending，`boss_msg_action_id` 指向该 boss_msg Action）
2. 老板反馈 → 前端调 `POST /api/authorization-requests/{id}/responses` → gateway 取出 `boss_msg_action_id` + `proposed_action_json`，组装 request body 调 agent service `POST /authorization/decide`
3. AuthorizationAgent 返回 `EventAnalysisOutput { actions, skipped_reason }`
4. 若 `actions` 非空 → gateway 创建面向消费者的 Action（`parent_action_id`=boss_msg_action_id）并执行 `_execute_action`；`authorization_request.status=approved`（或 `approved_with_modification`），`final_action_id` 写入；gateway 套模板生成 ack 通过 SSE 推给老板
5. 若 `actions` 为空 → 不创建面向消费者的 Action；`authorization_request.status` 按 `skipped_reason` 落 `rejected` / `rejected_by_guardrail`；gateway 按 `skipped_reason` 套模板生成 ack 推给老板
6. 超过 `deadline_at` 未回复 → `status=expired`，可选推一条 `boss_msg` 提醒

**与现有 HITL 的并存**：

- risk_level=low 的 action 仍走自动执行（不发起授权请求）
- phase2 中"需要老板先拍板"的场景统一走 `boss_msg(msg_type=authorization_request)` + `authorization_request` 工作流
- 旧的 `pending_approval` action 队列保留仅用于一期兼容，不作为二期主路径

**新增接口草案**：

- `GET /api/authorization-requests?shop_name=...&status=pending`
- `GET /api/authorization-requests/{id}`
- `POST /api/authorization-requests/{id}/responses`
- `POST /api/authorization-requests/{id}/expire`（内部任务调用，可不对前端开放）

#### B3. Action 执行战报（Post-action Report）

**触发**：action 执行成功后（email sent / sms sent / outreach_card_show 已弹且用户 `outreach_card_click.click_main_button` 后 `checkout_completed`）

| 类型   | 触发                                         | 台词模板                                                     | 通道                  |
| ---- | ------------------------------------------ | -------------------------------------------------------- | ------------------- |
| 拦截战报 | outreach_card 弹出后用户完成 `checkout_completed` | "Boss！刚才成功'拦截'一个要走的订单。我用了你授权的 10% 折扣卡片，追回 $120！这一波我们不亏。" | Chatbot 弹窗 + 金币掉落动效 |
| 失败复盘 | action 发出后 24h 仍无转化                        | "Boss，昨天给 James 发的免邮券他没用。我分析他可能已经买了竞品，下次建议改为赠品策略。"       | Chatbot 红点 + Inbox  |

**与成就体系打通**：累计 N 次成功战报 → 触发成就节点（见 B4）

**频控**：拦截战报实时触发但 30 分钟内同 shop 聚合（"Boss，刚才又拦截了 3 单，共 $380！"），避免轰炸

#### B4. 成就体系与情感化沟通

> **定位**：成就解锁是纯规则触发的固定业务场景（累计 N 单/N 天达阈值即触发），**不经过 Agent 决策**，由后端规则引擎在订单/事件落库时直接判断并产出通知。Agent 仅负责"经营低谷共情""数据驱动兴奋"这类需要结合上下文生成自然语言台词的场景。

- **成就节点（后端规则引擎触发）**：AI 促成订单数（100 / 1000 / 10000）、服务天数（7 / 30 / 100 / 365 / 1000）—— 阈值固定，由后端在订单/事件入库时比对累计值，命中即产出成就解锁通知，不调用 LLM
- **成就解锁通知**：不走 `boss_msg` action_type，由后端直接通过 SSE `achievement_unlock` 事件 + 邮件 + Chatbot 红点推送；通知内容从预设模板取，无需 AI 生成
- **表现**：Agent 头像切换（开香槟/戴墨镜/思考/流汗）、Logo UI 配色变化、bonus credit —— 由前端根据后端下发的成就节点 ID 渲染对应素材
- **动效**：交付时弹"庆祝彩带 + 金币掉落"动效，强化"AI 带来的 GMV"感知
- **经营低谷共情（Agent 决策）**：当日转化率下跌 / 大额弃购 / 退货激增时，由 EventAnalysisAgent 或 BriefingAgent 结合上下文生成自然语言台词，Agent 头像切"思考/流汗"，附复盘建议 —— 需要 LLM 生成文案，归属 `boss_msg`
- **数据驱动兴奋（Agent 决策）**：GMV 达成 80% 时触发"Boss，离我们制定的 $1000 目标只差一步了！"实时激励 —— 同样需要 LLM 生成激励文案，归属 `boss_msg`

#### B5. 汇报场景库（6 个标准场景，结构化模板）

**场景 1：运费挽回（目标①）**

- 触发：`page_dwell` > 120s on /shipping_policy + 当前购物车金额 > $100
- Agent 台词："Boss，这位大客户可能被 $15 运费吓跑了。给我一个'仅限 15 分钟内使用'的免邮券授权，我现在就去成交这单 $200 的生意。"
- 授权项：`coupon` 卡片（free_shipping code，15 分钟时效）
- 通道：Chatbot 红点 + 一键按钮
- 频控：P1，同一 customer 30 分钟内不重复发起
- 关联：模块 A coupon 卡 + 模块 D 频控

**场景 2：拦截战报（目标①）**

- 触发：`outreach_card_click.click_main_button` → 5 分钟内 `checkout_completed`
- Agent 台词："Boss！刚才成功'拦截'一个要走的订单。我用了你授权的 10% 折扣卡片，追回 $120！这一波我们不亏。"
- 授权项：无（事后回报）
- 通道：Chatbot 弹窗 + 金币掉落动效
- 频控：实时，30 分钟内同 shop 聚合
- 关联：B3 Action 战报 + B4 成就

**场景 3：支付链路预警（目标②）**

- 触发：连续 3 个 `payment_info_submitted` 后 5 分钟内无 `checkout_completed`
- Agent 台词："Boss，情况紧急！支付成功率异常掉速，我怀疑支付接口挂了。我建议暂时切换其他支付通道，并给受影响用户发了致歉消息，请确认！"
- 授权项：① 切换支付通道（调用 Shopify Admin API）② 给受影响用户批量发 `chatbot_msg` 致歉
- 通道：系统强弹窗 + 短信 + 邮件 + Chatbot 红点（四路齐发）
- 频控：P0，不受限
- 关联：模块 C 风险扫描 + B2 授权请求

**场景 4：库存流量错配（目标②）**

- 触发：`product_viewed` 5 分钟内同 SKU 激增 200% + 库存 ≤ 5
- Agent 台词："Boss，流量爆了但库存只剩 5 件！我建议现在开启'预售模式'或'到货提醒'卡片，防止流量浪费，方案已备好，是否执行？"
- 授权项：`outreach_card_show` card_type=`customer_conversation` 或新建 `preorder` 卡（预案二选一）
- 通道：Chatbot 红点 + 弹窗
- 频控：P0
- 关联：模块 C + B2 授权请求

**场景 5：大额弃购（目标①）**

- 触发：VIP 客户（purchase_count ≥ 3）`product_removed_from_cart` 清空金额 > $500 的购物车
- Agent 台词："Boss，有个严重损失预警。一位 VIP 客户刚刚清空了 $500 的购物车。我分析他可能在比价，建议我现在发一封'老客专属赠品'邮件，要把他抢回来吗？"
- 授权项：`event_email` 老客专属赠品邮件
- 通道：Chatbot 红点 + 邮件兜底
- 频控：P1，同 customer 24h 内不重复
- 关联：模块 C + B2 授权请求 + 模块 H VIP 记忆

**场景 6：高频退货（目标②）**

- 触发：同 SKU 当日 `product_removed_from_cart` ≥ 3 笔，且 chatbot 内用户反馈含"尺码/小"等关键词
- Agent 台词："Boss，这款商品今天被移除了很多次。根据反馈是尺码偏小。我建议在详情页置顶一条'尺码建议'，减少后续退货损失。"
- 授权项：在 Shopify Admin API 修改 product description（置顶尺码建议文案）
- 通道：Chatbot 红点
- 频控：P1，同 SKU 24h 内不重复
- 关联：模块 C + B2 授权请求 + ServiceAgent 退货数据

#### B6. 分工

| 角色      | 交付物                                                                                                                                                                                                                                                                                                                                              |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **后端·算法** | ① 新增 `briefing_agent.py`（`POST /briefings/generate`）<br>② 新增 `authorization_agent.py`（`POST /authorization/decide`，按钮场景不调 LLM，文本场景调 `parse_boss_reply`，guardrail 内部复检）<br>③ 新增 `store_manager_agent.py`（`POST /store-manager/respond`，按需调用 insight tools）<br>④ gateway 新增 `authorization_service.py` + 状态机 + ack 模板<br>⑤ gateway 新增 `action_report_service.py`（拦截战报 + 失败复盘 + 30 分钟聚合）<br>⑥ 成就规则引擎（订单/事件入库时比对阈值，触发 SSE `achievement_unlock`）<br>⑦ `authorization_request` 表 + 索引<br>⑧ 8 个 insight 工具（traffic / conversion / aov / inventory / campaign / anomalies / opportunities / risks） |
| **前端**   | ① 授权请求列表页 + 卡片（一键按钮 approve/reject/modify + 自然语言回复输入框）<br>② 晨间简报页（渲染 `BriefingContent`）<br>③ 成就页 + 头像切换 + Logo 配色变化<br>④ 拦截战报弹窗 + 金币掉落动效 + 彩带<br>⑤ SSE `authorization_request` / `authorization_request_resolved` / `action_report` / `achievement_unlock` / `briefing_push` / `risk_alert` 事件处理<br>⑥ `POST /api/authorization-requests/{id}/responses` 调用<br>⑦ StoreManager Chatbot 入口（与一期消费者 Chatbot 区分入口） |
| **设计**   | ① 6 个授权场景的对话气泡视觉稿 + 一键按钮交互<br>② 晨间简报页排版（key wins / losses / urgent risks / today recommendations 区块）<br>③ 成就节点视觉系统（勋章图标、等级标志、帽子/配色变化、bonus credit 展示）<br>④ 战报动效设计（金币掉落、彩带、音效触发点）<br>⑤ Agent 头像情绪状态视觉（开香槟/戴墨镜/思考/流汗）<br>⑥ 「Boss 称呼」+「店长人设」语气规范文档 |

#### B7. 验收标准

- 商家连续 7 天收到晨间简报，数据与 dashboard 一致
- 6 个场景在测试环境下均能触发授权请求，Agent 台词符合模板
- 商家自然语言回复"同意" → AuthorizationAgent 输出含 1 条面向消费者的 ActionDraft 的 `EventAnalysisOutput`，gateway 落库执行（目标 ≤ 10 秒，含一次 LLM 调用）
- 商家自然语言回复"换成 5% 折扣" → AuthorizationAgent 输出改写后的完整 ActionDraft，gateway 执行
- 商家自然语言回复"改成 100% 折扣"等突破护栏的修改 → AuthorizationAgent 输出空 actions + `skipped_reason=guardrail_rejected`，`status=rejected_by_guardrail`，gateway 套模板生成拒绝回执
- P0 风险事件从发生到通知 ≤ 60 秒；授权请求 deadline 15 分钟，过期自动作废
- 拦截战报实时触发，30 分钟内同 shop 聚合不轰炸
- 成就节点达成时，动效 + 邮件 + Chatbot 三路触达

---

### 模块 C：店铺级风险监控（Store-level Risk Scanner）

**现状差距**：EventAnalysisAgent 只看单个消费者事件流；无店铺维度异常扫描；产品文档提到的 StatusValidator / RiskControlValidator / ProfitInventoryValidator 三重验证器未实现。

#### C1. 风险扫描器（gateway 侧规则引擎 + agent service LLM 诊断）

**职责分离**：

- **规则扫描**：gateway `src/gateway/services/store_risk_scanner.py`（规则 + 阈值，不调 LLM）
- **LLM 诊断**：agent service `POST /store-risk/diagnose`（gateway 规则命中后调用，生成诊断文案 + 建议 Action 列表）

**规则扫描器输入**：店铺近 N 分钟的 EventStream + Shopify webhook 事件 + 库存/订单查询

**检测项**（事件信号严格使用第 0 节契约）：

- **支付链路断裂**：连续 3 个 `payment_info_submitted` 后 5 分钟内无 `checkout_completed` → P0
- **库存流量错配**：`product_viewed` 激增 + 库存 ≤ 5 → P0
- **退货激增**：某商品当日 `product_removed_from_cart` ≥ 3 笔 → P1
- **大额订单异常**：`checkout_completed` 金额 > $1000 但紧接 `payment_info_submitted` 失败 → P0
- **高额弃购**：`checkout_started` 金额 > $500 后 `product_removed_from_cart` 清空 → P1
- **挫败信号聚集**：同一会话 `rage_click` + `browser_tab_switch` 频发 → P1，触发 `customer_conversation` 卡片

**落地**：gateway 新 endpoint `POST /api/store-scan`（内部定时调度每 60s + webhook 触发）；命中后 gateway 调 agent service `POST /store-risk/diagnose`

**StoreRiskDiagnose endpoint**（agent service 暴露给 gateway）：`POST /store-risk/diagnose`

```json
{
  "shop_name": "string",
  "scan_window": { "start_at": "datetime", "end_at": "datetime" },
  "risk_signals": [
    { "risk_type": "payment_alert | stock_mismatch | return_spike | high_value_abandon | frustration_cluster",
      "severity": "P0 | P1 | P2", "summary": "string", "trigger_event_ids": ["string"] }
  ],
  "decision_context": "DecisionContext"
}
```

response body：`EventAnalysisOutput { analysis_summary, actions: list[ActionDraft], skipped_reason }`

#### C2. 三重验证器（补齐 action dispatcher 安全网关）

产品文档要求但一期未实现的 3 个验证器，在二期 action dispatcher 入口补齐：

| 验证器                       | 检查内容                          | 拒绝原因                  |
| ------------------------- | ----------------------------- | --------------------- |
| **StatusValidator**       | 用户状态是否已改变（已购买/已离开）            | `state_changed`       |
| **RiskControlValidator**  | 30 分钟防骚扰窗口，用户是否连续关闭 2 次弹窗     | `risk_cooldown`       |
| **ProfitInventoryValidator** | 折扣是否侵蚀利润，商品是否有库存             | `profit_insufficient` / `inventory_out` |

落地位置：`src/gateway/services/action_validators.py`（新增），在 `_execute_action` 之前串行调用；验证失败则 action 落 `rejected` + `rejection_reason` + `lesson_learned`。

#### C3. 与 EventAnalysisAgent 的关系

- gateway 规则扫描器**不调用 LLM**做行为分析，只用规则 + 阈值
- 命中后 gateway 调 agent service `/store-risk/diagnose`，传入结构化 `risk_signals` + `decision_context`，由 LLM 生成诊断文案 + 建议 Action 列表（通常为 `boss_msg(msg_type=authorization_request)` 请求老板授权处理）
- agent service 返回 `EventAnalysisOutput`（与其他接口同构），gateway 按既有逻辑持久化 + 执行
- 高风险直接进 P0 通知通道；低风险作为"晨间简报"的输入

#### C4. 分工

| 角色      | 交付物                                                                                                                                                       |
| ------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **后端·算法** | ① `store_risk_scanner.py`（规则引擎 + 阈值配置）<br>② `POST /api/store-scan` endpoint + 60s 定时调度 + webhook 触发<br>③ `store_risk_diagnose_agent.py`（`POST /store-risk/diagnose`）<br>④ `action_validators.py` 三重验证器 + 接入 `_execute_action`<br>⑤ `store_risk_event` 表 |
| **前端**   | ① 风险告警弹窗（P0 强弹窗 + 四路齐发 UI）<br>② SSE `risk_alert` 事件处理<br>③ Dashboard 风险事件列表                                                                                    |
| **设计**   | ① P0 风险告警强弹窗视觉（紧急感、四路齐发提示）<br>② 风险等级配色规范（P0 红 / P1 橙 / P2 蓝）<br>③ Dashboard 风险列表图标与状态标签                                                                          |

#### C5. 验收标准

- 模拟支付接口连续 3 次失败，60 秒内商家收到 P0 通知
- 退货激增场景下，Agent 主动建议"详情页置顶尺码建议"
- 三重验证器拒绝时 action 落 `rejected` + `rejection_reason`，可在 Dashboard 查看

---

### 模块 D：频控与触达优先级

**现状差距**：当前 EventAnalysisAgent 每次产出 1 条 action，无频控、无优先级、无商家自定义规则；产品文档要求的 30 分钟冷却 + 2 次关闭静默均未实现。

#### D1. 优先级矩阵（P0/P1/P2）

| 优先级 | 场景类型               | 触达渠道                   | 频控          |
| --- | ------------------ | ---------------------- | ----------- |
| P0  | 支付链路断裂、库存售罄、大额订单异常 | 系统强弹窗 + Push + 短信 + 邮件 | 实时触发，不受限    |
| P1  | 高意向客户挽回、爆款建议、营收达标  | Chatbot 红点 + Canvas 动态 | 30 分钟内不重复打扰 |
| P2  | 晨间简报、高光案例、情感陪伴     | 异步 Inbox + 上线时显示       | 每日 1-2 次    |

#### D2. 频控实现

- Redis 按 `shop + customer_id + action_type` 维度记录最近触达时间
- EventAnalysisAgent 在产出 action 前，调用 `check_frequency` 工具查询；命中频控则降级（P1→P2）或跳过（skipped_reason=`frequency_limited`）
- 商家可在 Chatbot 设置页调整频控参数 + 自定义 sys prompt（参考 Gemini 模式）

#### D3. 分工

| 角色      | 交付物                                                                                                          |
| ------- | ------------------------------------------------------------------------------------------------------------ |
| **后端·算法** | ① `frequency_service.py`（Redis 频控）<br>② `check_frequency` 工具接入 EventAnalysisAgent<br>③ 商家自定义 sys prompt 注入层<br>④ 频控参数 CRUD API |
| **前端**   | ① Chatbot 设置页"频控参数 + 店长指令"Tab<br>② P0/P1/P2 触达渠道开关 UI                                                          |
| **设计**   | ① 频控参数设置表单视觉<br>② 店长指令输入框（参考 Gemini 风格）<br>③ 渠道开关组件                                                              |

#### D4. 验收标准

- 同一客户 30 分钟内不会收到两条 P1 触达
- 商家修改频控参数后立即生效
- 商家自定义 sys prompt 后，Agent 语气/行为符合指令

---

### 模块 E：信息整合与资产沉淀

**现状差距**：无 Insights report；无"销售技巧库""客户性格档案"结构化沉淀；无社交分享。

#### E1. 客户性格档案（Customer Profile v2）

在现有 user_profile 基础上，新增结构化字段：

- `communication_preference`：偏好渠道（chat/email/sms/none）
- `price_sensitivity`：low/medium/high（由历史加购未付 + 折扣使用推算）
- `category_preference`：top 3 类目
- `logistics_sensitivity`：bool（是否反复查物流）
- `personality_tags`：["谨慎", "细节控", "比价型", ...]

由 SalesAgent / ServiceAgent 在对话中通过 `update_user_profile` 持续更新；EventAnalysisAgent 在每次触达前读取。

#### E2. 销售技巧库（Sales Playbook）

- 每次成功转化的对话回放，由 `briefing_service` 抽取"3 轮对话化解物流怀疑"类高光片段
- 存入 `sales_playbook` 表（shop 级别），按"客户类型 × 场景"索引
- SalesAgent 在 need_discovery / recommend 阶段可调用 `query_playbook` 工具检索相似场景话术

#### E3. 高光案例回放 + 社交分享

- Chatbot 内置"今日 AI 业绩战报"卡片，一键生成图片（GMV / 拦截单数 / 促成单数）
- 分享出口：复制图片 / 下载 / 一键发 Twitter、LinkedIn（OAuth）

#### E4. 分工

| 角色      | 交付物                                                                                                  |
| ------- | ---------------------------------------------------------------------------------------------------- |
| **后端·算法** | ① `customer_memory_v2` 表 + 字段补齐<br>② `sales_playbook` 表 + `query_playbook` 工具<br>③ 战报图片生成 API（Headless 渲染）<br>④ Twitter / LinkedIn OAuth 分享接口 |
| **前端**   | ① 客户档案页（性格档案 + 建议话术展示）<br>② 战报卡片 + 一键生成图片按钮<br>③ 分享出口 UI（复制 / 下载 / Twitter / LinkedIn）                  |
| **设计**   | ① 客户性格档案可视化（标签云、偏好雷达图）<br>② 战报图片模板（GMV / 拦截单数 / 促成单数 + 品牌元素）<br>③ 分享卡片预览样式                                 |

#### E5. 验收标准

- 商家点击某老客户时，Agent 能弹出性格档案 + 建议话术
- 战报图片可在 3 秒内生成，分享链接可在外部打开

---

### 模块 F：SMS 渠道接入

**现状差距**：完全没有 SMS 通道。

#### F1. 选型

- Twilio（首选，覆盖欧美）+ MessageMedia（备用，覆盖澳洲/东南亚）
- 配置项走 `agent.env`：`SMS_PROVIDER`、`TWILIO_ACCOUNT_SID`、`TWILIO_AUTH_TOKEN`、`TWILIO_FROM`

#### F2. 实现

- 新增 `src/gateway/external/sms_sender.py`，接口与 `EmailSender` 一致
- `_execute_action` 增加 `sms` 分支
- AI 决策：发送时间（避开商家本地夜间）+ 短信内容（≤160 字符）
- 频控：同 24h 内同一客户最多 2 条 SMS
- 合规：在 `customer_memory_v2` 维护 `sms_opt_in` 字段，未 opt-in 不发

#### F3. 分工

| 角色      | 交付物                                                              |
| ------- | ---------------------------------------------------------------- |
| **后端·算法** | ① `sms_sender.py`（Twilio 接入）<br>② `_execute_action` 增加 `event_sms` 分支<br>③ SMS 频控（24h 内 2 条上限）<br>④ `sms_opt_in` 字段维护 |
| **前端**   | ① 商家设置页 SMS 通道开关<br>② SMS 模板预览                                     |
| **设计**   | ① SMS 模板文案规范（≤160 字符 + 退订提示）<br>② 通道开关组件                          |

#### F4. 验收标准

- 弃单 2h 未付场景下，SMS 能在 30 秒内发出
- 商家可在设置页选择关闭 SMS 通道
- 未 opt-in 用户不收到 SMS

---

### 模块 G：Agent 辅助 Onboarding

**现状差距**：Shopify App Store 安装已通；自建站 SDK 接入靠手动教程；Custom event 无自助配置界面。

#### G1. Shopify / Shopline / WP（有 App Store 平台）

- 商家安装插件后，Agent 自动注册 general events
- Chatbot 内提供"自定义 event"对话入口：商家用自然语言描述"我想追踪用户点击哪个按钮"，Agent 生成 event 定义 + 前端埋点代码片段 + 安装指引

#### G2. 商家自建站

- 提供 SDK + API 两种接入
- **Agent 辅助模式**：商家上传网站源码或粘贴 HTML，Agent 自动定位注入点 → 生成 SDK 接入 patch → 商家确认后下发
- Custom event 同 G1

#### G3. 商家自定义 sys prompt

- Chatbot 设置页新增"店长指令"输入框，商家可写"我的店主打高端母婴，不要发大额折扣券，宁可发专属赠品"
- 该 sys prompt 注入 SalesAgent / EventAnalysisAgent 的 instructions

#### G4. 分工

| 角色      | 交付物                                                                                                                            |
| ------- | ------------------------------------------------------------------------------------------------------------------------------ |
| **后端·算法** | ① Onboarding Agent（自然语言 → event 定义 + 埋点代码片段）<br>② 自建站 HTML 解析 + 注入点定位（sandbox 执行）<br>③ 自定义 event 持久化 + 下发<br>④ 自定义 sys prompt 注入 instructions |
| **前端**   | ① Onboarding 向导页（多步骤引导）<br>② 自定义 event 对话入口<br>③ 埋点代码片段展示 + 一键复制<br>④ 自建站 HTML 上传/粘贴界面                                          |
| **设计**   | ① Onboarding 向导视觉（步骤进度、完成动画）<br>② 代码片段展示组件（语法高亮、复制按钮）<br>③ 自定义 event 配置表单                                                       |

#### G5. 验收标准

- 商家在 5 分钟内完成 Shopify 安装 + 至少 1 个自定义 event
- 自建站商家在 30 分钟内完成 SDK 接入

---

### 模块 H：长期记忆（User Memory v2）

**现状差距**：user_profile 已有，但缺"长期行为建模"和"在所有触达动作中应用"。

#### H1. 记忆维度（文档要求 + 契约事件映射）

| 记忆字段                       | 信号来源（契约事件）                                                                                 | 推断规则                  |
| -------------------------- | ------------------------------------------------------------------------------------------ | --------------------- |
| `communication_preference` | `click_chatbot` / `event_email.open` / `event_sms.open`                                    | 哪个渠道互动最多 → 偏好该渠道      |
| `price_sensitivity`        | `product_added_to_cart` 后 `product_removed_from_cart` + 后续 `coupon` 卡片 `click_main_button` | 频繁使用折扣 → high         |
| `category_preference`      | `product_viewed` × N 同 collection                                                          | top 3 类目              |
| `logistics_sensitivity`    | `click_shipping` 在 chatbot 内频次                                                             | 频次 ≥ 2 → true         |
| `personality_tags`         | `page_dwell` 长 + `scroll_depth` 高 + `rage_click`                                           | "细节控" / "犹豫型" / "急躁型" |
| `ad_source`                | UTM 参数（page_viewed.payload.utm）                                                            | 记录首次来源                |
| `historical_questions`     | chatbot 对话内容 + `call_human_service` reason                                                 | 累计问题清单                |
| `card_interaction_history` | `outreach_card_click`（click_type）                                                          | 偏好哪种卡片 / 哪种 CTA       |

#### H2. 记忆写入

- SalesAgent / ServiceAgent 在对话中通过 `update_user_profile` 写入
- EventAnalysisAgent 在每次事件分析后，把新观察到的信号（如"反复查物流"）写回
- Shopify webhook（orders/create）触发购买行为更新

#### H3. 记忆读取与应用

- 所有 Agent 的 instructions 动态注入"用户记忆摘要"
- EventAnalysisAgent 在选择 action_type 时，优先选用户偏好渠道
- SalesAgent 在 recommend 阶段，过滤"已退货 2 次"类用户的高风险推荐

#### H4. 分工

| 角色      | 交付物                                                                                                  |
| ------- | ---------------------------------------------------------------------------------------------------- |
| **后端·算法** | ① `customer_memory_v2` 表结构化字段<br>② `update_user_memory` 工具<br>③ 记忆推断规则（事件 → 字段值）<br>④ instructions 动态注入记忆摘要 |
| **前端**   | ① 客户档案页（完整记忆展示）<br>② 记忆字段编辑入口（商家可手动修正）                                                                  |
| **设计**   | ① 客户档案页信息架构（记忆维度分组展示）<br>② 编辑表单视觉                                                                          |

#### H5. 验收标准

- 同一客户第 3 次进店时，Agent 主动用其偏好渠道打招呼，不重复问已收集过的信息
- 商家可在"客户档案"页面查看完整记忆

---

## 3. 按角色分工总览矩阵

> 本节是 §2 各模块「分工」小节的汇总，便于每个人快速找到自己的活。**按交付顺序排列**。

### 3.1 后端·算法（田鑫）

| #     | 模块      | 交付物                                              | 优先级 | 估算   |
| ----- | ------- | ------------------------------------------------ | --- | ---- |
| 1     | A0      | `DecisionContext` 构建工具集                          | P0  | 1 周  |
| 2     | A       | EventAnalysisAgent 扩展 5 类 action_type + 7 类 card_type | P0  | 1.5 周 |
| 3     | A       | `CardTemplateConfig` 表 + CRUD API                | P0  | 0.5 周 |
| 4     | A       | `_execute_action` 增加 `outreach_card_show` / `event_sms` 分支 | P0  | 0.5 周 |
| 5     | D       | `frequency_service.py` + `check_frequency` 工具    | P0  | 1 周  |
| 6     | D       | 商家自定义 sys prompt 注入层 + 频控参数 CRUD API              | P0  | 0.5 周 |
| 7     | C       | `store_risk_scanner.py` 规则引擎 + `POST /api/store-scan` | P0  | 1 周  |
| 8     | C       | `store_risk_diagnose_agent.py` + `POST /store-risk/diagnose` | P0  | 0.5 周 |
| 9     | C       | `action_validators.py` 三重验证器接入 `_execute_action`  | P0  | 0.5 周 |
| 10    | B2      | `authorization_agent.py` + `POST /authorization/decide` | P0  | 1 周  |
| 11    | B2      | `authorization_service.py` + 状态机 + ack 模板 + `authorization_request` 表 | P0  | 1 周  |
| 12    | B2      | `store_manager_agent.py` + `POST /store-manager/respond` + 8 个 insight 工具 | P0  | 1.5 周 |
| 13    | B3      | `action_report_service.py`（拦截战报 + 失败复盘 + 30 分钟聚合）  | P0  | 0.5 周 |
| 14    | B4      | 成就规则引擎（订单/事件入库时比对阈值，触发 SSE `achievement_unlock`）  | P1  | 0.5 周 |
| 15    | B1      | `briefing_agent.py` + `POST /briefings/generate` | P1  | 1 周  |
| 16    | F       | `sms_sender.py`（Twilio）+ `_execute_action` `event_sms` 分支 + SMS 频控 | P1  | 1 周  |
| 17    | H       | `customer_memory_v2` 表 + `update_user_memory` 工具 + 记忆推断规则 + instructions 动态注入 | P1  | 1.5 周 |
| 18    | E       | `sales_playbook` 表 + `query_playbook` 工具 + 战报图片生成 API + Twitter/LinkedIn OAuth | P2  | 2 周  |
| 19    | G       | Onboarding Agent + 自建站 HTML 解析 + 自定义 event 持久化     | P2  | 2 周  |

> 总计约 17.5 周后端工作量。建议按 P0 → P1 → P2 顺序推进，P0 内部按 1→13 顺序（DecisionContext 是所有模块的基础）。

### 3.2 前端

| #     | 模块      | 交付物                                              | 优先级 | 估算   |
| ----- | ------- | ------------------------------------------------ | --- | ---- |
| 1     | A       | 7 类卡片组件（coupon 含 4 种交互样式：direct/spin/grid9/scratch）+ 共用容器 + 滑入动画 | P0  | 2.5 周 |
| 2     | A       | `outreach_card_click` 埋点上报 + `POST /api/events/actions/{action_id}/feedback` | P0  | 0.5 周 |
| 3     | A       | Chatbot 设置页"文案池 + Design"两个 Tab                  | P0  | 0.5 周 |
| 4     | D       | Chatbot 设置页"频控参数 + 店长指令"Tab                      | P0  | 0.5 周 |
| 5     | C       | 风险告警弹窗（P0 强弹窗）+ SSE `risk_alert` 事件处理 + Dashboard 风险列表 | P0  | 1 周  |
| 6    | B2      | 授权请求列表页 + 卡片（一键按钮 approve/reject/modify + 自然语言回复输入框） | P0  | 1.5 周 |
| 7     | B2      | SSE `authorization_request` / `authorization_request_resolved` 事件处理 + `POST /api/authorization-requests/{id}/responses` 调用 | P0  | 0.5 周 |
| 8     | B2      | StoreManager Chatbot 入口（与一期消费者 Chatbot 区分）        | P0  | 0.5 周 |
| 9     | B3/B4   | 拦截战报弹窗 + 金币掉落动效 + 彩带 + 成就页 + 头像切换 + Logo 配色变化     | P1  | 1.5 周 |
| 10    | B1      | 晨间简报页（渲染 `BriefingContent`）+ SSE `briefing_push` / `action_report` / `achievement_unlock` 事件处理 | P1  | 1 周  |
| 11    | F       | 商家设置页 SMS 通道开关 + SMS 模板预览                         | P1  | 0.5 周 |
| 12    | H       | 客户档案页（完整记忆展示 + 编辑入口）                             | P1  | 1 周  |
| 13    | E       | 客户性格档案可视化 + 战报卡片 + 一键生成图片 + 分享出口 UI（复制/下载/Twitter/LinkedIn） | P2  | 1.5 周 |
| 14    | G       | Onboarding 向导页 + 自定义 event 对话入口 + 埋点代码片段展示 + 自建站 HTML 上传界面 | P2  | 2 周  |

> 总计约 14.5 周前端工作量。前端可优先做 §3.2 #1（7 类卡片），它阻塞模块 A 的整体验收。

### 3.3 设计

| #     | 模块      | 交付物                                              | 优先级 | 估算   |
| ----- | ------- | ------------------------------------------------ | --- | ---- |
| 1     | A       | 7 类卡片视觉稿（含 4 种优惠券交互样式的动效设计）+ 卡片配色系统 + 关闭/CTA/表单组件规范 + 多语种文案占位规范 | P0  | 2.5 周 |
| 2     | D       | 频控参数设置表单 + 店长指令输入框（参考 Gemini 风格）+ 渠道开关组件          | P0  | 0.5 周 |
| 3     | C       | P0 风险告警强弹窗视觉 + 风险等级配色规范（P0 红/P1 橙/P2 蓝）+ Dashboard 风险列表图标与状态标签 | P0  | 1 周  |
| 4     | B2      | 6 个授权场景的对话气泡视觉稿 + 一键按钮交互                          | P0  | 1 周  |
| 5     | B4      | 成就节点视觉系统（勋章图标、等级标志、帽子/配色变化、bonus credit 展示）+ 战报动效设计（金币掉落、彩带、音效触发点）+ Agent 头像情绪状态视觉（开香槟/戴墨镜/思考/流汗） | P1  | 2 周  |
| 6     | B1      | 晨间简报页排版（key wins / losses / urgent risks / today recommendations 区块）+ 「Boss 称呼」+「店长人设」语气规范文档 | P1  | 1 周  |
| 7     | F       | SMS 模板文案规范（≤160 字符 + 退订提示）+ 通道开关组件                 | P1  | 0.5 周 |
| 8     | H       | 客户档案页信息架构（记忆维度分组展示）+ 编辑表单视觉                       | P1  | 1 周  |
| 9     | E       | 客户性格档案可视化（标签云、偏好雷达图）+ 战报图片模板（GMV/拦截单数/促成单数 + 品牌元素）+ 分享卡片预览样式 | P2  | 1.5 周 |
| 10    | G       | Onboarding 向导视觉（步骤进度、完成动画）+ 代码片段展示组件（语法高亮、复制按钮）+ 自定义 event 配置表单 | P2  | 1.5 周 |

> 总计约 12 周设计工作量。设计需先于前端启动 P0 视觉稿（§3.3 #1 阻塞前端 §3.2 #1）。

---

## 4. 技术架构变更

### 4.1 新增 / 修改文件清单

```
src/agent_core/
  ├── briefing_agent.py            [新增] 晨间简报 LLM 文案生成（被动接口，非 Agent 编排）；暴露 `POST /briefings/generate`，输入 gateway 聚合好的 metrics，输出 summary_text + today_suggestions
  ├── authorization_agent.py       [新增] 暴露 `POST /authorization/decide`；按钮场景内部不调 LLM；文本场景调 `parse_boss_reply`；guardrail 复检在 Agent 内部完成
  ├── store_manager_agent.py       [新增] 暴露 `POST /store-manager/respond`；以 AI 店长身份处理老板日常经营问答；轻上下文 + 重工具
  ├── store_risk_diagnose_agent.py [新增] 暴露 `POST /store-risk/diagnose`；gateway 规则扫描命中后调用
  └── event_analysis_agent.py      [修改] 接入频控检查 + 5 类 action_type + 7 类 card_type；读取 DecisionContext；输出统一为 list[ActionDraft]

src/tools/
  ├── build_decision_context.py    [新增] 聚合商家策略、商品候选池、优惠候选池、经营策略，生成统一 DecisionContext
  ├── check_frequency.py           [新增] 频控查询工具
  ├── build_decision_basis.py      [新增] 组装 DecisionBasis，写入 action_content.metadata
  ├── select_candidate_products.py [新增] 生成 candidate_products / substitution_candidates
  ├── select_eligible_offers.py    [新增] 生成 eligible_offers
  ├── query_playbook.py            [新增] 销售技巧库检索
  ├── parse_boss_reply.py          [新增] 解析商家自然语言回复 → list[ActionDraft] + skipped_reason
  ├── summarize_boss_context.py    [新增] 聚合 dashboard / actions / pending auth，供 StoreManagerAgent 使用
  ├── get_store_traffic_summary.py [新增]
  ├── get_conversion_summary.py    [新增]
  ├── get_aov_summary.py           [新增]
  ├── get_inventory_health.py      [新增]
  ├── get_campaign_performance.py  [新增]
  ├── get_store_anomalies.py       [新增]
  ├── get_top_opportunities.py     [新增]
  ├── get_top_risks.py             [新增]
  └── event_analysis/
      └── update_user_memory.py    [新增] 长期记忆写入

src/gateway/
  ├── external/
  │   ├── sms_sender.py            [新增] SMS 发送
  │   └── card_template_store.py   [新增] Card 模板配置存储
  ├── routers/
  │   ├── event.py                 [修改] 支持 5 类 action_type 执行 + 战报触发；响应体改为 list[ActionDraft]
  │   ├── briefing.py              [新增] 简报查询/推送
  │   ├── store_risk.py            [新增] 店铺风险扫描 endpoint
  │   ├── authorization.py         [新增] 授权请求发起 / 商家回复 / 过期清理
  │   └── onboarding.py            [新增] Agent 辅助安装
  ├── services/
  │   ├── store_risk_scanner.py    [新增] 店铺级风险规则扫描引擎（规则 + 阈值，不调 LLM）
  │   ├── frequency_service.py     [新增] Redis 频控
  │   ├── action_validators.py     [新增] 三重验证器（StatusValidator / RiskControlValidator / ProfitInventoryValidator）
  │   ├── playbook_service.py      [新增] 销售技巧库
  │   ├── authorization_service.py [新增] 授权请求持久化 + 超时过期
  │   └── action_report_service.py [新增] 战报生成 + 聚合
  ├── schemas/
  │   └── event_analysis.py        [修改] action_type 收敛 + Card 子类 + AuthorizationRequest schema
  └── alembic/versions/
      └── xxx_phase2_tables.py     [新增] card_template_config / sales_playbook / customer_memory_v2 / authorization_request / action_report / store_risk_event / briefing_log

frontend/app/routes/
  ├── app.cards.$cardType.tsx      [新增] 7 类卡片渲染
  ├── app.briefing.tsx             [新增] 晨间简报页
  ├── app.achievements.tsx         [新增] 成就/战报页
  ├── app.authorization.tsx        [新增] 授权请求列表 + 一键按钮 + 自然语言回复
  ├── app.customer-memory.tsx      [新增] 客户档案页
  └── app.onboarding.tsx           [新增] 自助安装向导
```

### 4.2 数据库新增表

- `card_template_config`：shop_id、card_type、campaign_naming_rule、copy_pool_json、design_json、targeting_json
- `sales_playbook`：shop_id、customer_type、scenario、dialogue_summary、outcome、created_at
- `customer_memory_v2`：customer_id、communication_preference、price_sensitivity、category_preference、logistics_sensitivity、personality_tags_json、sms_opt_in、updated_at
- `store_risk_event`：shop_id、risk_level、event_type、content_json、status、created_at
- `briefing_log`：shop_id、date、content_json、push_status
- `authorization_request`：auth_request_id、shop_name、customer_id、boss_msg_action_id、scenario_type、trigger_event_ids、request_message、proposed_action_json、priority、status、response_source、boss_decision、boss_reply_text、modified_action_json、final_action_id、reason、deadline_at、resolved_at、created_at
- `actions` 表新增列：`parent_action_id`（外键 → actions 表）、`msg_type`（boss_msg 子枚举）、`card_type`（outreach_card_show 子枚举）
- `action_report`：shop_name、action_id、report_type（intercept_success / failure_review）、content_json、aggregated_with、created_at

### 4.3 SSE 事件类型扩展

在现有 15 种 SSE 事件基础上，新增：

- `card_show`：卡片弹出（含 card_type、template_config）
- `card_interact`：用户与卡片交互（impression/click/convert/dismiss）
- `briefing_push`：晨间简报推送
- `risk_alert`：P0 风险告警
- `achievement_unlock`：成就解锁 + 动效触发
- `authorization_request`：主动授权请求推送（含 auth_request_id、boss_msg_action_id、request_message、proposed_action 摘要、deadline_at、available_decisions）
- `authorization_request_resolved`：授权请求处理结果推送（含 decision、boss_ack_message、final_action_id）
- `action_report`：战报推送（拦截战报 / 失败复盘）

### 4.4 频控 Redis Key 设计

```
freq:{shop}:{customer_id}:{action_type}    → last_ts (sorted set)
freq:{shop}:{customer_id}:daily_count      → int (per day)
auth_pending:{shop}:{customer_id}          → auth_request_id（避免重复发起）
```

### 4.5 授权请求状态机

> `authorization_request` 是 gateway 内部工作流对象，状态机只活在 `authorization_request` 表里。`boss_msg(msg_type=authorization_request)` 这个 Action 的执行=推送给老板（一次完成，无审批状态）；面向消费者的 Action 在审批通过后才创建并执行。

```
[pending]   # boss_msg Action 已推送，authorization_request 已创建
   │
   │  前端 POST /api/authorization-requests/{id}/responses
   │  → gateway 调 AuthorizationAgent /authorization/decide
   │  → 返回 EventAnalysisOutput { actions, skipped_reason }
   │
   ├── actions 非空（approve / approve_with_modification，guardrail 通过）
   │       → create consumer Action (parent_action_id=boss_msg_action_id)
   │       → _execute_action
   │       → status = approved / approved_with_modification
   │       → gateway 套模板生成 ack "已执行 + 概要" 推给老板
   │
   ├── actions 为空 + skipped_reason=boss_rejected
   │       → status = rejected
   │       → gateway 套模板生成 ack "已拒绝" 推给老板
   │
   ├── actions 为空 + skipped_reason=guardrail_rejected
   │       → status = rejected_by_guardrail
   │       → gateway 套模板生成 ack "修改超出护栏，已拒绝" 推给老板
   │
   ├── actions 为空 + skipped_reason=parse_failed
   │       → status 保持 pending（等老板重新回复），或视实现落 rejected
   │       → gateway 套模板生成 ack "没听懂，能再说一次吗" 推给老板
   │
   └── deadline_at 到期 ────────────────────────────────────> [expired]
```

补充约束：

- guardrail 复检在 AuthorizationAgent 内部完成，gateway 不做二次校验
- 面向消费者的 Action 的执行结果记录在 `action.status`（sent/failed），不回写为 `authorization_request.status`
- `boss_ack_message` 不属于 AI 契约，由 gateway 根据 `actions` 是否为空 + `skipped_reason` + action 执行结果套模板生成
- `expired` 后若商家要求重试，应新建一条 `authorization_request`（及对应的 boss_msg Action），而不是复用旧记录
- 老板在普通聊天入口发送的消息，gateway 必须先判断是否命中待处理 `auth_request_id`；若命中则走 `/authorization/decide`，否则走 `/store-manager/respond`

---

## 5. 优先级与排期

| 优先级 | 模块                        | 工作量估算 | 依赖               |
| --- | ------------------------- | ----- | ---------------- |
| P0  | 模块 A0（DecisionContext）    | 1 周   | —                |
| P0  | 模块 A（7 类 Outreach Card）   | 3 周   | 前端组件 + 后端 schema + A0 |
| P0  | 模块 D（频控 + P0/P1/P2）       | 1 周   | Redis            |
| P0  | 模块 C（店铺级风险扫描 + 三重验证器）     | 1.5 周 | 模块 D             |
| P0  | 模块 B2/B3（主动授权请求 + 战报）     | 2 周   | 模块 C + 模块 A      |
| P1  | 模块 B1/B4（晨间简报 + 成就）       | 1.5 周 | 模块 B2            |
| P1  | 模块 F（SMS）                 | 1 周   | Twilio 接入        |
| P1  | 模块 H（长期记忆 v2）             | 1.5 周 | 现有 user_profile  |
| P2  | 模块 E（资产沉淀 + 社交分享）         | 2 周   | 模块 B             |
| P2  | 模块 G（Agent 辅助 Onboarding） | 2 周   | 前端向导             |

总计约 16.5 周后端工作量 + 14.5 周前端 + 12 周设计（含联调与测试），建议拆 3 个 Sprint 交付：

- **Sprint 1（P0，6 周）**：A0 → A → D → C → B2/B3。完成"主动触达 + 主动授权 + 风险扫描"核心闭环
- **Sprint 2（P1，4 周）**：B1/B4 + F + H。补齐"晨报 + 成就 + SMS + 长期记忆"
- **Sprint 3（P2，4 周）**：E + G。完善"资产沉淀 + Onboarding"

---

## 6. 风险与未决事项

1. **大转盘/九宫格/刮刮乐前端实现复杂度**：考虑引入轻量 Canvas 库或自研，需 UI 设计师介入。
2. **SMS 合规**：欧美 SMS 营销需用户 opt-in，需在 customer_memory 中维护 `sms_opt_in` 字段。
3. **Agent 辅助自建站接入**：自动定位注入点有安全隐患，需 sandbox 执行 + 商家确认。
4. **简报 LLM 成本**：每日每店 1 次 LLM 调用，可考虑用 LLM_FALLBACK（gpt-4.1-mini）而非 PRIMARY。
5. **7 类卡片文案多语种**：10 组 × 7 类 × N 语种 = 大量翻译，需先确定首批语种（建议英/法/德/日/中 5 种）。
6. **商家自定义 sys prompt 与 guardrails 冲突**：需要在 prompt 注入层做隔离，避免商家 prompt 突破 guardrails。
7. **三重验证器误拒**：StatusValidator / ProfitInventoryValidator 阈值过严可能误拒合法 action，需配套 reject reason 展示 + 商家可申诉入口。
8. **AuthorizationAgent LLM 时延**：文本场景下 approve 链路含 1 次 LLM 调用，P0 场景需保证 ≤10 秒；必要时 P0 强制走按钮路径。

---

## 7. 附录：与一期系统的接入点

- EventAnalysisAgent 修改后，输入统一为 `trigger_events + DecisionContext`，输出统一为 `EventAnalysisOutput { analysis_summary, actions: list[ActionDraft], skipped_reason }`，Agent 永远只产出 `ActionDraft`，不再有 `result_type=authorization_request` 分支。其中 `action_type` 收敛为契约 5 类，`outreach_card_show` 携带 7 类 `card_type`，`boss_msg` 携带 3 类 `msg_type`；晨间简报走独立被动接口 `POST /api/briefings/generate`，成就解锁走后端规则引擎 + SSE `achievement_unlock`，均不归属 action_type；gateway 收到 `boss_msg(msg_type=authorization_request)` 时，执行该 Action（推送给老板）并附带创建 `authorization_request` 工作流记录，审批通过后再创建面向消费者的 Action（`parent_action_id` 指向那条 boss_msg Action）执行
- 二期 HITL 主路径调整为："老板先授权"的场景走 `boss_msg(msg_type=authorization_request)` + `authorization_request` 工作流；旧 `pending_approval` action 审批流仅保留兼容，不再作为 phase2 推荐模式。风险级别是否需授权由业务场景决定，不再简单等价于 `risk_level=high`
- Dashboard 新增"卡片效果"分桶视图（按 card_type × click_type 双维度聚合）
- 前端 Chatbot 设置页扩展为"店长指令 + 频控参数 + 文案池 + Design"四个 Tab

---

## 8. 附录：EventAnalysisAgent 触发矩阵（事件 → 卡片）

> 把《WIP》文档第 5 节"Default Agent 操作模板"用契约事件重写，作为 EventAnalysisAgent 决策 SOP。

| 触发事件（契约）                                                       | 行为动机       | 推荐卡片（card_type） / action               | 频控         |
| -------------------------------------------------------------- | ---------- | -------------------------------------- | ---------- |
| `page_viewed` 首次访问                                             | 建立信任、引导核心页 | `customer_conversation` 欢迎语            | P2，每会话 1 次 |
| `product_viewed` PDP                                           | 提升商品理解     | `customer_conversation` 卖点解释           | P2         |
| `page_dwell` > 20s on PDP                                      | 犹豫、需推动     | `customer_conversation` FAQ 提示         | P1         |
| `scroll_depth` ≥ 50% + 多次 `product_viewed` 同 SKU               | 强意向        | `customer_conversation` 规格引导           | P1         |
| `product_added_to_cart`                                        | 推高 AOV     | `product_recommendation` Bundle 卡      | P1         |
| 加购后 `page_dwell` > 30s                                         | 避免流失       | `chatbot_msg` 主动询问                     | P1         |
| `checkout_started`                                             | 减少结算流失     | `customer_conversation` Checkout 协助    | P1         |
| `checkout_started` 后 `page_dwell` > 20s 或 `browser_tab_switch` | 高流失风险      | `chatbot_msg` 主动协助                     | P1         |
| `cart_viewed` 停留较久                                             | 找犹豫原因      | `chatbot_msg` 原因提问                     | P1         |
| `collection_viewed` 折扣专区                                       | 强刺激转化      | `countdown` 限时倒计时                      | P1         |
| 新客 `page_dwell` > 15s                                          | 推动注册       | `coupon` 新客专属                          | P2         |
| 回访用户 `page_viewed`                                             | 激活老客       | `product_recommendation` 个性化           | P2         |
| 多 `product_viewed` 无 `product_added_to_cart`                   | 避免跳出       | `product_recommendation` 对比推荐          | P2         |
| `search_submitted` 0 结果                                        | 避免流失       | `chatbot_msg` 搜索协助                     | P1         |
| `scroll_depth` > 80%                                           | 推动下一步      | `product_recommendation` Next-Step     | P2         |
| `checkout_contact_info_submitted` 含 email                      | 锁住机会       | `event_email` 欢迎邮件                     | P2         |
| `checkout_started` 后离站（无 `checkout_completed`）                 | 减少弃单       | `event_email` + `event_sms` 弃单挽回       | P1，2h 触发   |
| `checkout_completed`                                           | 提高复购       | `event_email` Follow-up                | P2         |
| `click_shipping`                                               | 提升体验       | `chatbot_msg` 物流问答                     | P1         |
| `product_removed_from_cart`                                    | 挽回         | `customer_conversation` 移除原因调查         | P1         |
| `rage_click`                                                   | 挫败信号       | `customer_conversation` 安抚 + FAQ       | P0         |
| `outreach_card_click.card_info_submit`                         | 收到联系方式     | `event_email` 专属跟进                     | P2         |
| `outreach_card_click.add_to_cart`                              | 加购转化       | `product_recommendation` 关联推荐          | P1         |
| `outreach_card_click.click_main_button`                        | 高意向        | 跟随 CTA，不重复弹卡                           | —          |
| `payment_info_submitted` 后 5 分钟无 `checkout_completed`          | 支付异常       | 模块 C P0 告警 + `chatbot_msg` 致歉          | P0         |
| `product_viewed` 激增 + 库存 ≤ 5                                   | 流量库存错配     | 模块 C P0 + `customer_conversation` 预售引导 | P0         |
