# AI Sales Agent 市场化前产品完善 PRD

> 文档版本：v1.0  
> 基线日期：2026-08-05  
> 产品阶段：已完成技术型 MVP，进入首批付费商家 / Shopify App Store 上市准备  
> 适用范围：`openai_agents`（Agent、Gateway、旧版 Admin 前端）与 `customer-behavior-tracker`（当前 Shopify Admin 前端、Web Pixel、消费者 Chatbot）  
> 本 PRD 的目标：明确“上市前必须补齐什么”，不替代现有算法与接口设计文档

---

## 0. 执行摘要

AI Sales Agent 已经具备一个较强的技术型 MVP：能够理解购物与售后意图，搜索和推荐 Shopify 商品，查询优惠、运费、税费、订单与物流，完成加购和结账，并基于消费者行为流生成邮件或站内消息动作。产品真正有差异化的部分，是“实时行为理解 → 主动判断 → 选择触点 → 安全执行 → 接收反馈”的闭环，而不是普通 FAQ Chatbot。

当前仍不适合直接面向不熟悉产品的公共市场商家。主要问题不是再缺几个 Agent 工具，而是缺少完整的产品闭环：

1. 商家安装后没有清晰的配置、知识同步、测试和上线流程，难以确认“AI 是否已经学会我的店铺”。
2. 转人工目前主要是收集邮箱并落一条记录，没有真正可处理、可接管、可关闭的 Inbox 工作流。
3. 知识文件上传后尚未真正进入索引，机器人配置能力有后端模型但没有完整商家界面。
4. 主动触达缺少频控、冲突处理、静默规则和完整效果归因，容易打扰消费者，也难以证明价值。
5. 现有销售/客服指标含占位值、口径偏差和模拟身份，不能直接作为面向商家的可信经营数据。
6. 多个商家数据查询和动作接口处在白名单路径中，公共上市前必须完成租户隔离、鉴权、限流和审计。
7. 缺少套餐、试用、用量、升级/降级和 App Store 上架所需的商业化体验。

因此，本 PRD 建议把接下来版本定义为“Market-ready V1”，先建立可信、可配置、可接管、可度量的闭环，再扩展复杂卡片、SMS、AI 店长晨报等增量功能。

### 0.1 产品决策

- 首发定位：**面向 Shopify 成长型 DTC 商家的行为驱动 AI 销售与客服助手**。
- 核心承诺：帮助消费者更快找到合适商品、完成购买，并自动解决高频售后问题；在不确定或高风险时平滑转给人工。
- 核心差异化：主动行为理解与安全执行，不以“全渠道 Helpdesk 功能最多”为首发目标。
- 市场化顺序：先做 Shopify Online Store；首发不同时扩张 Shopline、WordPress 和自建站。
- 首发渠道：站内 Chatbot + 站内主动消息。Email 仅在取得合法联系信息、同意和商家配置后启用；SMS/WhatsApp 延后。
- 复杂转盘、九宫格、刮刮乐、成就体系不进入上市前 P0。

---

## 1. 背景、范围与假设

### 1.1 项目构成

| 子系统 | 当前职责 | 本 PRD 关注点 |
| --- | --- | --- |
| 消费者 Chatbot | 商品咨询、销售推荐、购物车/结账、订单/物流/政策查询、转人工 | 基础聊天体验、上下文、人工接管、反馈与信任 |
| Behavior Pixel / Tracker | 采集页面、商品、购物车、搜索、结账等行为 | 事件质量、身份关联、隐私、主动触发 |
| SalesAgent / ServiceAgent | 购物与售后编排、工具调用、语言处理、Guardrail | 能力开关、可测试、失败兜底、答案准确性 |
| EventAnalysisAgent | 分析行为序列并决定是否触达 | 频控、安全、候选约束、效果闭环 |
| Gateway | Shopify 鉴权、会话、动作、指标、审批和数据存储 | 多租户安全、可靠性、审计与统一数据口径 |
| Shopify Admin | 当前以销售价值和客服价值看板为主 | Onboarding、Inbox、知识库、AI 配置、审批和分析 |

### 1.2 假设

- 首批目标是小规模邀请制 Beta，再进入 Shopify App Store 公共分发。
- 团队规模有限，因此优先复用 Shopify 原生 OAuth、App Embed、Web Pixel、Checkout 和 App Pricing。
- 首发商家主要使用 Shopify 原生商品、库存、订单、政策与结账；第三方复杂变体、订阅和退货平台作为后续集成。
- 英文是首发商家后台的最低完整语言；中文后台可继续保留。消费者端可自动识别多语言，但只有经过测试的语言才能对外声明支持。
- 本文中的“已实现”只代表代码存在，不代表已经通过生产规模、合规和体验验收。

### 1.3 不在本版本解决的事项

- 不建设完整的 Klaviyo 替代品或全渠道营销自动化平台。
- 不建设具备排班、复杂 SLA、工单合并和大型呼叫中心能力的企业级 Helpdesk。
- 不接入广告投放和广告预算自动优化。
- 不自动创建未被商家授权的优惠码，不允许 AI 编造库存、优惠、物流承诺或退货结果。
- 不同时支持 Shopify、Shopline、WooCommerce 和任意自建站。

---

## 2. 产品定位与用户

### 2.1 一句话定位

AI Sales Agent 是一个安装在 Shopify 店铺内的 AI 销售与客服员工：它理解商品、政策、订单和实时购物行为，在正确时机提供个性化帮助，并把无法安全解决的问题交给商家。

### 2.2 首发 ICP

| 维度 | 建议范围 |
| --- | --- |
| 商家类型 | 有独立站增长诉求的 DTC 品牌，而非纯代发或超大型企业客服中心 |
| 经营规模 | 日订单约 10–200 单、商品数约 50–5,000，客服/运营 1–10 人 |
| 典型品类 | 服饰、美妆、家居、礼品、消费电子配件等需要选购建议的品类 |
| 核心痛点 | 流量转化低、重复售前/售后问题多、无法全天响应、弃购原因不可见 |
| 购买动机 | 希望一个产品同时提升销售转化和客服自助率，且不愿维护复杂规则 |

### 2.3 用户角色

| 角色 | 主要任务 | 成功感知 |
| --- | --- | --- |
| 店主 / 运营负责人 | 安装、设定目标、审批高风险动作、查看销售效果 | 10–15 分钟可上线；知道 AI 做了什么、为什么、带来什么结果 |
| 客服人员 | 查看升级会话、接管、回复、关闭问题、修正知识 | 不丢会话；接手时已有摘要、客户和订单上下文 |
| 消费者 | 找商品、比较、问政策、查订单、处理问题 | 快、准、不重复描述；必要时能找到真人 |
| 产品运营 / 内部管理员 | 观察质量、定位失败、控制风险和成本 | 能按商家、技能、模型和渠道定位异常并回滚 |

### 2.4 核心待办（Jobs to be Done）

1. 当商家刚安装应用时，他需要确认商品、政策和 Chatbot 都已正确连接，并能在上线前测试。
2. 当消费者犹豫或找不到商品时，AI 应结合当前页面、购物车和店铺目录给出可执行的建议。
3. 当消费者查询订单或物流时，AI 应安全验证身份并提供结构化、可信的信息。
4. 当 AI 不确定、消费者生气或问题高风险时，系统应将完整上下文交给人工，而不是只说“稍后联系”。
5. 当 AI 主动触达消费者时，商家需要确认它没有过度打扰、没有越权，并能看到真实效果。
6. 当商家看到“AI 带来收入/解决问题”的数据时，他需要理解口径并能追溯到会话、动作和订单。

---

## 3. 当前版本能力盘点

### 3.1 结论性盘点

| 能力域 | 当前状态 | 代码层事实 | 市场化判断 |
| --- | --- | --- | --- |
| Shopify 安装与集成 | 部分完成 | 有 OAuth、App Bridge、App Embed、Web Pixel、订单/购物车相关 Webhook 和隐私 Webhook | 缺少面向商家的可视化安装检查、失败修复和上线向导 |
| 消费者聊天壳 | 基本完成 | 有展开/收起、SSE 流式回复、历史、建议问题、未读提示、移动端开关、中英 UI | 需补消息状态、反馈、页面上下文、可访问性和异常恢复验收 |
| AI 销售 | 较强 | 已接入商品搜索、热销、加购、查看购物车、优惠、结账、支付方式、运费、税费 | 已具备首发核心，需提升可控性、结构化卡片和效果归因 |
| AI 客服 | 部分完成 | 已接入订单、物流、退货状态、政策、知识搜索、运费/税费、转人工 | 退换货执行、订单修改等高风险动作未形成可配置闭环 |
| 商品/优惠 UI | 部分完成 | 当前消费者端能渲染商品、优惠、加购、结账摘要与审批 | 后端可发出的 review/bundle 事件未在当前事件契约中完整接通；订单/物流缺结构化卡片 |
| 人工升级 | 原型 | 可收集问题与邮箱并写入 `human_handoff`，Admin 可读列表 | 没有状态、负责人、通知、人工回复、接管/释放、内部备注与关闭流程 |
| 知识库 | 原型 | 有搜索和上传 API；上传文件保存到磁盘 | 上传接口明确标注“索引 deferred”，商家上传后可能无法被 AI 使用，属于 P0 闭环缺失 |
| AI 配置 | 后端部分完成 | 有 persona、communication style、FAQ、欢迎语、预设问题、头像/颜色、营业时间等设置模型 | 当前主 Admin 信息架构中没有完整配置与预览/发布流程 |
| 行为追踪 | 部分完成 | Web Pixel 采集页面、商品、加购/移除、结账、搜索、分类；前端补充 PDP 停留和变体选择 | 事件去重、购买闭环、身份合并、同意管理和数据质量可视化需完善 |
| 主动触达 | 技术原型 | 行为缓冲后由 EventAnalysisAgent 选择 email/site_message，支持低风险执行和高风险审批 | 缺频控、安静时段、冲突优先级、明确同意、真实 offer 候选约束和可靠归因 |
| 商家分析 | 技术原型 | 有销售、客服、漏斗、商品卡曝光、行为信号和动作列表 API | 存在 converted 占位值、模拟用户显示、自助率按消息而非会话、收入/转化口径混用等问题 |
| Shopify API 合规 | 阻断项 | `shopify_client.py` 仍混用 Admin REST 与 GraphQL，订单、履约、退款、政策、配送等存在 REST 路径，评价查询还依赖未公开 REST 端点 | 新公共应用上架前需逐项迁移到受支持的 GraphQL API/官方集成；无受支持路径的功能先关闭 |
| 安全与租户隔离 | 阻断项 | Gateway 多个 dashboard、metrics、events、sessions、human-handoff 路径在鉴权白名单或前缀内 | 公共上市前必须修复；所有 merchant 查询/审批必须由 token 中 shop 约束 |
| 商业化 | 未完成 | 未发现完整套餐、试用、用量和订阅体验 | 公共 App Store 发布前必须补齐 |

### 3.2 已有技术资产应优先复用

- SalesAgent 与 ServiceAgent 的双向切换、SSE 流式输出、会话持久化。
- Shopify Storefront/Admin 数据查询、购物车与原生 Checkout。
- 商品、优惠、订单、物流、政策、运费和税费工具。
- 输入/输出 Guardrail、PII 处理、退货/退款承诺限制。
- EventAnalysisAgent 的事件序列分析、动作持久化与审批框架。
- Web Pixel、行为事件、动作反馈和看板聚合基础。
- 当前 Admin 的中英国际化、图表与 Shopify 嵌入式应用框架。

### 3.3 不应直接当成“已交付”的内容

- `docs/PRD-phase2.md` 中的 7 类 Outreach Card、AI 店长简报、成就、SMS、长期记忆等多数仍是规划，不应出现在首发销售承诺中。
- `src/tools` 中存在不等于 Agent 当前可调用。比如 bundle、review、return execution、user profile update 等工具目前未全部挂到正在运行的 Agent 工具列表。
- 旧 `frontend/` 中的页面不等于当前 `customer-behavior-tracker` Admin 已经提供同等入口。
- 上传成功不等于知识已解析、索引并可被回答使用。

---

## 4. 竞品与基准能力

### 4.1 竞品选择

| 竞品 | 选择原因 |
| --- | --- |
| Shopify Inbox | Shopify 商家使用成本最低、原生集成最强，是 Chat 与 AI 销售助手的最低体验基线 |
| Gorgias AI Agent | 电商客服/销售 Agent 与人工 Helpdesk 融合的代表，强在技能、动作、交接和质量分析 |
| Tidio Lyro | 中小商家容易上手，Shopify 商品推荐、实时同步、购物车上下文和加购体验成熟 |
| Klaviyo Customer Agent | 代表“同一个 AI 跨 Web Chat、Email、SMS、WhatsApp”，并将技能、工具、内容和 Guidance 产品化 |

### 4.2 功能对比

图例：✅ 已有；△ 部分/原型；— 缺失；★ 可形成差异化。

| 能力 | 本产品当前 | Shopify Inbox | Gorgias AI Agent | Tidio Lyro | Klaviyo Customer Agent | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| 商品/政策/订单原生上下文 | ✅ | ✅ | ✅ | ✅ | ✅ | 已达到基础门槛 |
| 商品推荐与商品卡 | ✅ | ✅ | ✅ | ✅ | ✅ | 继续强化推荐解释与当前页面上下文 |
| Chat 内加购/结账 | ✅ | △ | ✅ | ✅ | △ | 是首发优势之一 |
| 订单/物流自助 | ✅ | ✅ | ✅ | ✅ | ✅ | 需要结构化状态卡和严格身份验证 |
| 退货/取消等动作 | △ | △ | ✅ | △ | ✅ | 首发可先安全升级人工，P1 再开放动作 |
| 人工 Inbox/分配/接管 | — | ✅ | ✅ | ✅ | ✅ | 上市前 P0 必补 |
| 营业时间/离线承诺 | 后端有、前端弱 | ✅ | ✅ | ✅ | ✅ | 上市前补齐配置和消费者提示 |
| FAQ/快捷问题管理 | 后端有、前端弱 | ✅ | ✅ | ✅ | ✅ | 上市前补齐管理、排序、预览 |
| 知识源管理和同步状态 | △ | 自动 | ✅ | ✅ | ✅ | 上传到可用的闭环是 P0 |
| 上线前 Playground 测试 | — | △ | ✅ | ✅ | ✅ | P0，降低错误上线风险 |
| Tone/规则/技能开关 | 后端有、前端弱 | ✅ | ✅ | ✅ | ✅ | 需要产品化而不是暴露 system prompt |
| 消费者图片/文件 | — | ✅ | ✅ | ✅ | △ | 损坏商品场景重要，放 P1 |
| 多语言消费者应答 | ✅ 算法、UI 有限 | ✅ | ✅（官方称 80+） | ✅ | ✅ | 必须建立测试语言清单，避免过度声明 |
| 质量反馈/会话评分 | — | ✅ | ✅ | ✅ | ✅ | P0 补“是否解决/赞踩”，P1 做训练闭环 |
| AI 原因/来源/性能分析 | △ 技术日志 | △ | ✅ | ✅ | ✅ | 商家侧需要可理解的理由和知识缺口 |
| 多渠道同一 Agent | △ Email 主动 | 站内+邮件跟进 | Chat/Email/SMS | 多渠道 | Web/Email/SMS/WhatsApp | 首发不追全渠道，P2 再扩 |
| 实时行为驱动主动决策 | ★ ✅ 原型 | △ 自动消息 | △ shopper engagement | △ proactive | △ flows/segments | 应作为核心差异化，但必须先加频控和归因 |
| 商家动作审批 | ★ △ | — | 动作可配置 | — | Guidance/规则 | 可形成“安全自治”差异化 |

### 4.3 从竞品得到的产品要求

1. Shopify Inbox 已经提供会话管理、商品/折扣分享、即时答案、订单状态、团队分配、客户信息收集与邮件跟进，因此“有一个聊天窗口”不构成竞争门槛。
2. Gorgias 把 AI 能力组织为 Skills、Knowledge、Actions、Tone、Handover，并允许商家查看表现与原因；本产品也应使用业务化配置，而不是让商家编辑不可控的原始 Prompt。
3. Tidio 的 Shopify 商品能力包含实时目录同步、当前 URL 上下文、购物车感知、缺货感知、商品卡和 Chat 内加购；本产品应补齐页面上下文和商品同步可见性。
4. Klaviyo 使用 Skills、Tools、Content、Guidance 四层模型，并要求上线前 review content、配置 guidance、确认技能、Playground 测试和逐渠道开启；这一流程非常适合作为本产品 Onboarding 参考。
5. 竞品都把“转人工”视为 AI 的安全网，而不是一句提示。因此 Inbox 和接管闭环必须早于复杂主动营销玩法。

### 4.4 公开资料来源

- [Shopify Inbox 产品页](https://www.shopify.com/inbox)
- [Shopify Inbox 会话管理](https://help.shopify.com/en/manual/inbox/conversations)
- [Shopify Inbox 即时答案](https://help.shopify.com/en/manual/inbox/chat-settings-and-appearance/instant-answers)
- [Shopify Inbox 营业时间与自动首条回复](https://help.shopify.com/en/manual/inbox/chat-settings-and-appearance/availability-and-first-reply)
- [Gorgias AI Agent explained](https://docs.gorgias.com/en-US/ai-agent-explained-497772)
- [Gorgias AI Agent 人工交接](https://docs.gorgias.com/en-US/customize-how-ai-agent-hands-over-to-your-team-6008591)
- [Tidio Lyro Shopify 商品推荐](https://help.tidio.com/hc/en-us/articles/15960742181148-Product-Recommendations-for-Shopify)
- [Tidio Shopify 订单状态](https://www.tidio.com/integrations/get-order-status-from-shopify/)
- [Klaviyo Customer Agent 入门](https://help.klaviyo.com/hc/en-us/articles/37659268052635)
- [Klaviyo Customer Agent 上线流程](https://help.klaviyo.com/hc/en-us/articles/44483282667163)

---

## 5. Market-ready V1 目标与指标

### 5.1 版本目标

1. 新商家不需要团队协助即可完成安装、知识同步、测试和开启 Chatbot。
2. 消费者从咨询到加购/结账、从订单查询到问题解决均有完整成功、失败和人工兜底路径。
3. AI 的主动触达可控、不过度打扰，不生成虚假优惠或越权动作。
4. 商家看到的销售与客服数据可追溯、可解释，并能指导下一步优化。
5. 产品满足公共 Shopify 应用的基础鉴权、隐私、计费、可靠性和审核要求。

### 5.2 北极星指标

**每周由 AI 有效协助的消费者数（Weekly AI-assisted Shoppers）**

有效协助满足以下任一条件：

- AI 会话后 7 天内产生可归因的商品点击、加购、结账或购买；
- 售后会话被消费者确认“已解决”，且未在 24 小时内升级人工；
- AI 将问题完整升级人工，并由人工在 SLA 内处理。

这个指标同时覆盖销售、服务和安全交接，比单纯消息量或调用量更接近商家价值。

### 5.3 上市前目标值

目标值适用于邀请制 Beta 的连续 14 天；公共 GA 前需再次校准。

| 维度 | 指标 | 目标 |
| --- | --- | --- |
| 激活 | 安装后 15 分钟内完成首次测试的商家比例 | ≥ 70% |
| 激活 | 安装后 24 小时内成功开启 Chatbot | ≥ 60% |
| 可靠性 | Chat API 成功率 | ≥ 99.5% |
| 体验 | 首个可见响应 P95 | ≤ 2.5 秒 |
| 体验 | 有工具调用的完整回答 P95 | ≤ 10 秒，期间持续显示明确进度 |
| 质量 | 上市回归题集 grounded answer 通过率 | ≥ 95% |
| 质量 | 严重政策/价格/库存幻觉 | 0 |
| 服务 | AI 会话级自助解决率 | Beta ≥ 45%，按意图拆分 |
| 服务 | 人工升级请求遗漏率 | 0 |
| 销售 | AI 推荐后加购率 | 展示绝对值及对照组 uplift，不预设虚高承诺 |
| 主动触达 | 卡片关闭/负反馈率 | ≤ 25%；超过阈值自动降频 |
| 数据 | 核心指标与原始事件抽样对账准确率 | ≥ 99% |
| 安全 | 跨店数据访问 | 0 |

### 5.4 Guardrail 指标

- 退订、投诉、明确要求停止后仍触达：0。
- 未经配置生成或承诺折扣：0。
- 未验证身份展示订单个人数据：0。
- 高风险动作绕过审批或人工：0。
- Chatbot 导致页面交互阻塞、主题明显错位或移动端结账遮挡：0 个 P0/P1 缺陷。

---

## 6. 目标信息架构与核心流程

### 6.1 商家 Admin 信息架构

| 一级导航 | 核心内容 |
| --- | --- |
| Home | 上线状态、今日 AI 价值、待处理事项、风险提示、快速测试 |
| Inbox | AI/人工会话、升级队列、搜索筛选、接管、回复、关闭 |
| AI Agent | 销售/客服技能开关、品牌语气、规则、Escalation、测试台 |
| Knowledge | Shopify 数据源、网页/文档/FAQ、同步状态、冲突与缺口 |
| Proactive | 主动场景、渠道、频控、安静时段、审批队列、效果 |
| Analytics | Overview、Sales、Service、Quality、Proactive、指标说明 |
| Settings | Chat 外观、营业时间、通知、隐私、套餐用量、团队权限 |

### 6.2 商家首次上线流程

```mermaid
flowchart LR
    A["安装并授权"] --> B["检查权限与连接"]
    B --> C["同步商品、库存、政策"]
    C --> D["设置品牌语气与人工交接"]
    D --> E["Playground 测试典型问题"]
    E --> F["启用主题 App Embed"]
    F --> G["预览店铺并上线"]
    G --> H["24 小时健康检查"]
```

### 6.3 消费者问题处理流程

```mermaid
flowchart TD
    A["消费者发问"] --> B["身份、页面、购物车和会话上下文"]
    B --> C["识别技能并读取可信数据"]
    C --> D{"可安全完成?"}
    D -->|是| E["回答或执行允许动作"]
    E --> F["展示结构化结果"]
    F --> G["是否解决 / 赞踩反馈"]
    D -->|否| H["生成摘要和升级原因"]
    H --> I["进入 Inbox 并通知人工"]
    I --> J["人工接管、回复、关闭"]
```

### 6.4 主动触达流程

行为事件进入统一事件层，经身份合并、场景识别、频控、候选商品/优惠约束、风险判断后生成 Action Draft。低风险且商家允许自动执行的动作可发送；其他动作进入审批。发送、展示、点击、关闭、加购、结账、购买和退订均回写同一 `action_id`，用于效果归因与后续降频。

---

## 7. 功能需求

优先级定义：

- P0：公共上市或付费 Beta 的阻断项。
- P1：Market-ready V1 完整能力，可在 P0 稳定后交付。
- P2：验证 PMF 后扩展。

### 7.1 P0-01 多租户安全、权限与审计

**目标：** 任何商家、消费者或匿名请求都不能读取、修改其他店铺的数据或动作。

| ID | 需求 | 验收标准 |
| --- | --- | --- |
| SEC-01 | 所有 Admin 数据读取、配置、审批、会话和人工升级接口必须验证 Shopify Session Token | 不再信任 query/body 中的 `shop`；以 token 中店铺为准，跨店请求返回 403 |
| SEC-02 | Storefront Chat、历史、购物车同步、行为上报使用签名 App Proxy 或短期 visitor token | token 绑定 shop + session/visitor；篡改 shop、session 或过期 token 均失败 |
| SEC-03 | 审批和高风险动作校验 shop、actor、action 状态与幂等键 | 重复点击不重复执行；非所属商家无法审批 |
| SEC-04 | 对聊天、历史、事件、转人工、上传增加速率限制和负载上限 | 超限返回友好错误；不能造成跨租户资源挤占 |
| SEC-05 | 记录配置修改、知识发布、人工接管、审批、自动动作和敏感数据访问审计 | 商家可看近 90 天关键审计；内部可按 request/action id 排障 |
| SEC-06 | 完成数据保留、导出、客户删除、商店删除的真实执行与可验证日志 | 三类 Shopify 隐私 Webhook 可在测试店完成端到端验证 |
| SEC-07 | 增加每店和全局 Kill Switch | 可立即停用 Chat、主动触达、Email 或全部 AI 动作，不影响 Admin 访问 |
| SEC-08 | 审计并迁移 Shopify Admin REST 调用 | 新公共应用路径只使用 Shopify 当前支持的 GraphQL Admin API；未公开/不受支持端点不得进入生产 |

**当前特别风险：** `JwtSessionMiddleware` 将多个 `/api/dashboard/`、`/api/metrics/`、`/api/events/`、会话和 `human-handoff` 路径放入白名单；此设计必须在公共部署前重构。

### 7.2 P0-02 五步 Onboarding 与上线检查

**目标：** 新商家 10–15 分钟内理解产品、完成最小配置并安全上线。

| 步骤 | 页面要求 | 关键验收 |
| --- | --- | --- |
| 1. 连接 Shopify | 展示授权状态、店铺、必要 scope 和错误修复 | 缺 scope 时提供重新授权，不出现无解释的空看板 |
| 2. 同步数据 | 商品/变体/库存/政策/折扣/订单能力的进度、数量、最后时间 | 每类数据有 pending/syncing/ready/warning/error；支持重试 |
| 3. 配置 AI | 品牌简介、语气、禁止承诺、可用技能、人工交接方式 | 预置模板可直接使用；必填项不足时不能误上线 |
| 4. 测试 | Playground 提供商品推荐、退货政策、订单查询、转人工四组测试 | 使用生产相同工具但不执行真实营销动作；显示来源和通过/待修复 |
| 5. 启用 | App Embed 状态、店铺预览、移动端预览、上线开关 | 深链进入主题编辑器；系统回查 Embed 生效后才标记完成 |

补充要求：

- Onboarding 进度持久化，可中断后继续。
- Home 常驻“上线健康度”，而非完成向导后消失。
- 若知识未 ready、Gateway 不可达、App Embed 未开启或人工交接未配置，必须显示明确阻断原因。
- 提供首日任务：完成 5 个测试问题、打开店铺预览、确认第一条真实会话。

### 7.3 P0-03 Knowledge Hub：从上传到可回答

**目标：** 商家清楚知道 AI 知道什么、不知道什么，且所有“上传成功”都能被检索验证。

| ID | 需求 | 验收标准 |
| --- | --- | --- |
| KB-01 | 自动连接 Shopify 商品、库存、政策和店铺页面 | 展示来源数量、最后同步、失败项；商品变更在 SLA 内更新 |
| KB-02 | 文件上传完成解析、切分、索引和租户隔离 | 状态经过 uploaded → processing → ready/error；ready 后测试查询能召回 |
| KB-03 | 支持 URL、FAQ/snippet、PDF/DOCX/TXT/MD/CSV 管理 | 可新增、预览、禁用、删除、重试；删除后不再被召回 |
| KB-04 | 每个来源展示可用性、更新时间、语言、字符/页面数和错误 | 不能用“已上传”冒充“可回答” |
| KB-05 | Playground 答案展示商家可见的引用来源与工具结果摘要 | 商家能跳转到对应商品、政策、网页或文件片段 |
| KB-06 | 记录“无答案、低置信、来源冲突”问题 | 可按频次排序并一键创建 FAQ 或修改来源 |
| KB-07 | 发布机制 | P0 至少支持 Draft 测试后 Apply；P1 增加版本、回滚和多人审批 |

### 7.4 P0-04 AI Agent 配置与技能开关

**目标：** 将现有 persona、style、FAQ 和工具能力变成商家能理解的产品配置。

配置分为四层：

1. Brand：店铺简介、称呼、语气、回答长度、禁用表述。
2. Skills：商品推荐、优惠查询、运费税费、订单追踪、退货政策、转人工等开关与前置条件。
3. Actions：允许读取、允许执行、需消费者确认、需商家审批四种权限级别。
4. Escalation：显式要求人工、愤怒、低置信、敏感主题、来源冲突和工具失败时的处理。

| ID | 需求 | 验收标准 |
| --- | --- | --- |
| AGT-01 | 技能卡显示状态、数据依赖、示例问题和最近成功率 | 缺依赖时自动 disabled 并说明原因 |
| AGT-02 | 商家只编辑业务规则，不直接编辑完整 system prompt | 系统 Guardrail 与商家内容隔离；FAQ 中的指令文本不能改变 Agent 行为 |
| AGT-03 | 配置修改必须经过 Playground 测试提示和明确 Apply | 未发布配置不影响线上；发布后记录版本与操作者 |
| AGT-04 | 优惠、退款、退货、订单修改设置金额/范围/审批边界 | AI 只能使用真实候选，不得自行创造 code 或承诺结果 |
| AGT-05 | 每技能提供 10–20 条默认回归用例 | 发布前显示通过率及失败示例 |

### 7.5 P0-05 Merchant Inbox 与人工接管 MVP

**目标：** 转人工之后问题可被真实处理，不丢失、不重复、不让消费者重新描述。

#### Inbox 列表

- 状态：New、Open、Waiting on customer、Resolved、Closed。
- 负责人：AI、Unassigned、具体员工。
- 筛选：状态、是否升级、意图、情绪、时间、是否含订单。
- 搜索：邮箱、订单号、session id、消息关键词。
- 未读数和新升级通知；至少支持 Admin 内通知与 Email 通知。

#### 会话详情

- 完整 AI/消费者/人工时间线，明确标记工具、错误、升级和接管时间。
- 右侧客户上下文：身份、语言、当前页、购物车、最近订单、最近行为、同意状态。
- AI 升级摘要：用户诉求、已确认信息、已调用工具、引用政策、失败原因、建议下一步。
- 人工动作：Take over、Reply、Ask AI to draft、Release to AI、Resolve、Reopen。
- P1 增加内部备注、@mention、标签和冲突检测。

#### 消费者端

- 清楚显示当前由 AI 还是人工回复。
- 营业时间内显示预期响应；非营业时间收集邮箱并说明预计回复时间。
- 人工回复通过同一 Chat 会话返回；消费者离开页面后可由 Email 继续，但需保留线程关系。
- 人工接管期间 AI 不得继续自动回复，除非人工主动 Release。

#### 验收标准

- 任何 `human_handoff` 在 5 秒内创建 Inbox 会话并触发通知。
- 人工打开会话时无需再次询问订单号/邮箱等已收集内容。
- 两名员工同时打开时可看见接管状态，不能产生双重 AI/人工回复。
- 会话 Resolve 后消费者再次发消息可 Reopen 或创建新线程，规则明确。

### 7.6 P0-06 消费者 Chatbot 基础体验补齐

| ID | 功能 | 体验要求与验收 |
| --- | --- | --- |
| CHAT-01 | 当前页面上下文 | 请求携带当前 product/variant/collection/page type；用户问“这个适合我吗”时无需再问商品名 |
| CHAT-02 | 购物车感知 | 每轮可读取最新购物车，推荐不重复、缺货不推荐、加购后数量正确 |
| CHAT-03 | 可管理快捷问题 | 商家配置问题、答案/路由、顺序、语言与启停；首屏最多展示 3–5 个 |
| CHAT-04 | 消息生命周期 | 明确发送中、AI 思考/工具进度、失败、重试、停止生成；网络恢复不重复提交 |
| CHAT-05 | 结构化服务卡 | 订单、物流、退货状态提供状态、时间线、关键 CTA，而不是长文本 |
| CHAT-06 | 完整事件渲染 | 当前 Agent 可能发出的 product/discount/review/bundle/cart/checkout/handoff/error 均有处理；未支持事件上线前关闭对应工具 |
| CHAT-07 | 解决反馈 | 会话结束或关键回答后提供“已解决/未解决”和赞踩；未解决可补充原因或转人工 |
| CHAT-08 | 信任提示 | 首次明确“AI 助手”、隐私说明和人工入口；政策/订单答案不使用虚假确定语气 |
| CHAT-09 | 无障碍与移动端 | 键盘操作、焦点圈、ARIA、对比度、动态字体；主流移动主题不遮挡导航/加购/结账 |
| CHAT-10 | 多语言一致性 | UI、快捷问题、错误、日期/币种和 Agent 回答语言一致；混合语言有回归测试 |
| CHAT-11 | 订单身份验证 | 订单号查询至少验证邮箱；敏感动作采用更强验证；失败次数受限且不泄露订单存在性 |
| CHAT-12 | 反馈与停止联系 | 消费者可关闭主动消息并选择本会话不再提示；明确停止后持久化 suppression |

P1 再增加图片/文件上传、跨设备登录后历史、语音输入和更丰富的比较表；这些不阻断首发。

### 7.7 P0-07 安全主动触达 MVP

**产品取舍：** 首发只提供三类模板，不做 7 类卡片和游戏化优惠。

1. `assistant_nudge`：简短帮助提示或快捷问题。
2. `product_recommendation`：最多 3 个真实有货商品。
3. `cart_recovery`：购物车提醒或商家已存在的优惠。

| ID | 需求 | 验收标准 |
| --- | --- | --- |
| PRO-01 | 统一 Decision Context | AI 只从候选商品、真实 offer、商家规则和用户同意状态中选择 |
| PRO-02 | 频控 | 默认每会话最多 1 次主动弹出；30 分钟最多 1 次；连续关闭 2 次后 24 小时静默，可配置更严格值 |
| PRO-03 | 优先级与冲突 | 同一屏最多 1 个主动组件；Checkout 帮助高于推荐，高于欢迎；Chat 打开时改为消息而非叠加弹窗 |
| PRO-04 | Quiet hours 与同意 | Email/SMS 严格按同意、时区和退订状态；站内消息也尊重 suppression |
| PRO-05 | 自治级别 | Suggest only / Auto low-risk / Auto allowed 三档；默认 Auto low-risk |
| PRO-06 | 审批中心 | 展示目标消费者、触发信号、候选、文案、风险、预计过期；支持修改后批准、拒绝和批量处理 |
| PRO-07 | 送达状态 | Draft、Pending approval、Approved、Delivered、Viewed、Clicked、Converted、Dismissed、Failed、Suppressed |
| PRO-08 | 反馈闭环 | 展示、点击、关闭、加购、购买都绑定 action id，不能只统计生成动作 |
| PRO-09 | 负反馈降频 | 关闭率/负反馈超过阈值时自动暂停场景并通知商家 |
| PRO-10 | 失败兜底 | 商品缺货、offer 失效、页面已进入 Checkout、用户已购买时发送前再次校验并取消 |

### 7.8 P0-08 指标准确性与 Analytics V1

#### 数据基础

- 建立统一 ID：`shop_id`、`visitor_id`、`customer_id`、`behavior_session_id`、`chat_session_id`、`action_id`、`order_id`。
- 明确定义匿名访客与登录客户的合并规则，禁止错误合并。
- 每个事件包含 `event_id`、`occurred_at`、`received_at`、`source`、schema version 和幂等键。
- 建立事件质量面板：延迟、重复、丢失、非法 payload、Pixel/Webhook 状态。

#### 必须修正的当前口径

| 当前问题 | 修正要求 |
| --- | --- |
| `converted=0` 占位 | 通过 action feedback/order join 得到真实值；无法计算时显示“数据不足”，不能显示 0 冒充 |
| attributed revenue / sent count 被显示为 conversion rate | 转化率必须是 converted actions 或 converted conversations / eligible exposures；收入单列 |
| self-service rate 按未升级用户消息数计算 | 改为会话级：AI resolved conversations / eligible AI conversations |
| 商品曝光列表使用 mock 用户名/头像 | 用 Anonymous visitor、真实客户或脱敏 ID；不得伪造身份 |
| 漏斗各阶段独立 distinct count | 使用同一 cohort/session 的顺序漏斗，后阶段人数不得因口径不一致大于前阶段 |
| 销售归因缺对照 | 同时展示 assisted、last-touch 与 holdout uplift；默认不要把所有后续购买归因给 AI |

#### Analytics 页面

| 页面 | 核心指标 |
| --- | --- |
| Overview | 有效协助消费者、AI 会话、AI assisted revenue、AI resolved、待人工、服务健康 |
| Sales | 推荐曝光/点击/加购/结账/购买漏斗，按技能/商品/场景分组 |
| Service | 会话级解决率、升级率、首次响应、CSAT、订单/物流/政策意图表现 |
| Quality | 赞踩、无答案、工具失败、低置信、来源冲突、Guardrail 拦截、语言 |
| Proactive | eligible、delivered、viewed、clicked、dismissed、converted、suppressed 和 holdout uplift |

每个指标必须提供 tooltip：定义、分子、分母、时间窗口、时区、数据延迟和归因方式。所有聚合可下钻到去敏后的会话/动作。

### 7.9 P0-09 稳定性、可观测性与降级

| ID | 需求 | 验收标准 |
| --- | --- | --- |
| OPS-01 | 服务 SLO 与健康状态 | Admin 能看到 Chat、目录同步、行为 Pixel、Email/消息通道状态 |
| OPS-02 | 端到端 request/trace id | 从前端消息到 Gateway、Agent、工具和 Shopify API 可串联 |
| OPS-03 | 超时与降级 | 商品/订单工具失败时不编造；给出重试或人工入口；非关键分析故障不影响 Chat |
| OPS-04 | 幂等与重试 | Webhook、事件、加购、审批、Email 和动作执行可安全重试 |
| OPS-05 | 多实例 | SSE/动作广播从进程内队列迁移到 Redis Pub/Sub 或等价方案 |
| OPS-06 | 成本与配额 | 每店记录对话、模型 token、工具、邮件/消息用量；达到阈值提醒而非突然失效 |
| OPS-07 | 发布与回滚 | 配置、Prompt、模型、技能支持灰度；严重问题可按店铺回滚 |

### 7.10 P0-10 套餐、试用与 Shopify 上架体验

**建议首发套餐结构（价格另行验证）：**

- Free trial：完整体验但限制 AI conversations / 主动动作量。
- Starter：Chatbot + 基础销售/客服 + Inbox。
- Growth：主动触达、审批、进阶分析、更多会话量。
- 超量：优先提供清晰用量和升级，不首发复杂按 token 计价。

需求：

- 使用 Shopify App Pricing；支持免费试用、月付、年付、升级/降级和订阅状态同步。
- Settings 展示当前 plan、用量、周期、预计超量、升级入口和功能限制原因。
- 达量前 80%/100% 提醒；不能在消费者会话中静默失败。
- 卸载、冻结、重装、试用结束和付款失败均有明确状态处理。
- 准备隐私政策、服务条款、支持邮箱、状态页、帮助中心、卸载反馈和数据删除说明。
- App Store 描述只承诺真实已上线能力；不得把规划中的 SMS、7 类卡片或“全自动经营”写成现成功能。

Shopify 当前要求公共应用使用 Shopify App Pricing 或 Billing API，并要求嵌入式应用使用 Session Token、功能可通过 UI 完成、数据同步准确、上架信息真实。参见 [Shopify App Store requirements](https://shopify.dev/docs/apps/launch/shopify-app-store/app-store-requirements) 与 [Shopify App Pricing](https://shopify.dev/docs/apps/launch/billing/shopify-app-pricing)。

---

## 8. P1 功能：形成完整竞争力

| 模块 | 功能 | 价值 |
| --- | --- | --- |
| 售后动作 | 在消费者确认和商家规则内支持取消订单、修改地址、发起退货/换货 | 从“回答”升级到“解决”，对标 Gorgias/Klaviyo |
| Inbox 协作 | 分配、标签、内部备注、@mention、保存回复、批量关闭、工作时间 SLA | 支持 2–10 人团队协作 |
| 富媒体 | 消费者图片/文件上传，AI 识别损坏商品/收据并交接 | 解决高频售后取证问题 |
| 质量训练闭环 | 从负反馈/升级会话生成知识缺口和 Guidance 建议，经商家批准后发布 | 产品随真实会话改进 |
| 客户记忆 | 结构化偏好、已购、价格敏感、语言和联系偏好；可查看、纠正、删除 | 个性化但保持可控和合规 |
| 实验 | 触达场景、商品排序、文案的 holdout/A/B | 证明增量价值，不依赖虚假归因 |
| 高级配置 | 不同技能的语气、规则、受众与动作权限 | 支持更复杂品牌 |
| 结构化推荐 | 比较表、组合商品、评论摘要、替代品和补货提醒 | 提升销售决策效率 |
| 多语言 QA | 按主要语言维护测试集、UI 文案、知识召回和人工交接 | 从“模型会说”升级为“产品可承诺” |
| 通知 | Browser/Email，后续移动端；支持每类事件订阅 | 提高人工接单率 |

---

## 9. P2 功能：PMF 后扩展

| 模块 | 功能 | 前置条件 |
| --- | --- | --- |
| 多渠道 | 双向 Email、SMS、WhatsApp，同一客户和会话上下文 | 同意、退订、地区规则、模板和成本体系完善 |
| 7 类 Outreach Card | 倒计时、包邮进度、反馈奖励、复杂优惠玩法 | 三类基础主动模板已验证正 uplift 且负反馈可控 |
| AI 店长 | 晨报、风险提醒、自然语言经营问答、动作战报 | 指标可信、动作审计和 Attribution 稳定 |
| 长期策略 | Playbook、自动洞察、基于历史结果调整策略 | 有足够商家和稳定标签数据 |
| 第三方集成 | Loop/AfterShip、Recharge/Skio、Yotpo/Smile、Klaviyo 等 | 明确 ICP 需求和接口维护能力 |
| 其他平台 | Shopline、WooCommerce、自建站 | Shopify 留存与付费模型已验证 |
| 游戏化优惠 | 转盘、九宫格、刮刮乐 | 品牌适配、无障碍、欺诈和促销合规方案成熟 |

---

## 10. 关键体验规范

### 10.1 空、加载、失败、权限和过期状态必须完整

每个 Admin 模块至少设计：首次空状态、加载、部分数据、完整数据、无权限、连接失效、同步失败、数据延迟、套餐限制、服务不可用。不得用空白区域或 `0` 掩盖无法计算。

### 10.2 AI 必须“说明正在做什么”，但不暴露内部思维链

- 消费者看到业务进度：“正在检查库存”“正在查询订单”。
- 商家看到结构化依据：触发信号、使用的数据源、选择的商品/offer、适用规则、失败工具。
- 不展示模型内部自由推理全文，不把敏感内部 Prompt 暴露给商家或消费者。

### 10.3 任何自动化都有撤回和控制

- 商家可暂停单技能、单主动场景、单渠道或整个 AI。
- 消费者可关闭主动提示、请求人工和停止联系。
- 高风险动作有明确审批状态、过期时间和审计。

### 10.4 主题兼容与性能预算

- Chatbot 脚本异步加载，不阻塞 LCP 和购买主路径。
- App Embed 开启/关闭立即生效，不修改主题核心文件。
- Shadow DOM 已作为隔离基础，仍需覆盖 20 个常见免费/付费主题和移动端 Safari/Chrome。
- 断开 Agent 服务时，店铺浏览、加购和 Checkout 必须正常工作。

---

## 11. 版本拆分与建议排期

以下为小团队建议顺序，实际工期需工程拆解后确认。每个 Sprint 为 2 周。

### Sprint 0：上市阻断项（2 周）

- SEC-01～08：鉴权、租户绑定、审批幂等、限流、审计、Kill Switch 与 Shopify API 合规。
- Shopify Admin API 合规审计：迁移 REST 调用，关闭未公开评价端点及暂时无受支持实现的能力。
- 修复知识上传“成功但未索引”。
- 修正核心指标占位、模拟身份和明显错误口径。
- 建立端到端 trace、错误告警和回归测试集。

**Exit：** 安全测试无跨店访问；知识上传可被测试召回；看板不再展示伪造/占位数据。

### Sprint 1：安装到上线（2 周）

- 五步 Onboarding、连接/同步状态、App Embed 检查。
- AI Agent 基础配置、技能开关、营业时间和人工交接配置。
- Knowledge Hub 列表、状态、重试、删除和测试引用。
- Playground 与默认回归问题。

**Exit：** 未接受培训的商家可在 15 分钟内完成测试和预览。

### Sprint 2：消费者与人工闭环（2 周）

- Inbox 列表/详情/状态/接管/回复/关闭/通知。
- 页面与购物车上下文、订单/物流卡、消息重试与解决反馈。
- AI/人工状态同步、营业时间和离线承诺。
- 当前所有允许的 SSE 事件端到端渲染。

**Exit：** 20 个典型销售/服务场景全部有成功、失败和人工兜底路径。

### Sprint 3：主动触达与可证明价值（2 周）

- 三类主动模板、Decision Context、频控、quiet hours、suppression。
- 自治级别、审批中心、发送前再校验。
- Action 全链路反馈、同 cohort 漏斗和可信 Attribution。
- Overview/Sales/Service/Quality/Proactive 指标及说明。

**Exit：** 触达可暂停、可追溯、不过度打扰；任何收入数字可下钻到动作和订单。

### Sprint 4：付费 Beta 与上架（2 周）

- Shopify App Pricing、套餐/用量/试用状态。
- 帮助中心、隐私/条款、状态页、卸载反馈。
- 性能、无障碍、主题兼容和灾难演练。
- 邀请 5–10 家设计伙伴连续运行 14 天，修复 P0/P1。
- 准备 App Store 截图、说明、测试账号和英文演示视频。

**Exit：** 满足 §13 Go/No-Go，才能提交公共审核。

---

## 12. 依赖与数据契约

### 12.1 建议新增核心对象

| 对象 | 关键字段 |
| --- | --- |
| `knowledge_source` | shop_id, type, status, sync_at, version, error, enabled |
| `agent_skill_setting` | shop_id, skill, enabled, action_mode, prerequisites, version |
| `conversation` | shop_id, channel, visitor/customer, status, owner, ai_state, last_message_at |
| `handoff` | conversation_id, reason, urgency, summary, status, assignee, sla_at |
| `message` | conversation_id, actor_type, delivery_status, content, attachments, trace_id |
| `action` | shop_id, conversation/session, scene, channel, status, risk, decision_basis |
| `action_feedback` | action_id, event_type, occurred_at, value, order_id, dedupe_key |
| `consent_preference` | shop_id, customer/visitor, channel, state, source, updated_at |
| `audit_log` | shop_id, actor, operation, target, before/after hash, trace_id, created_at |
| `usage_meter` | shop_id, metric, quantity, billing_period, last_reported_at |

### 12.2 事件命名

建议收敛为稳定的过去式业务事件，统一 schema version：

- `page_viewed`, `product_viewed`, `collection_viewed`, `search_submitted`
- `product_added_to_cart`, `product_removed_from_cart`
- `checkout_started`, `checkout_completed`, `order_created`
- `chat_opened`, `message_sent`, `answer_feedback_submitted`
- `handoff_requested`, `human_takeover_started`, `conversation_resolved`
- `action_delivered`, `action_viewed`, `action_clicked`, `action_dismissed`, `action_suppressed`

兼容层可继续接收旧 `page_view`、`product_view` 等名称，但对外分析只使用统一语义层。

---

## 13. 公共上市 Go / No-Go

仅在以下条件全部通过时进入 Shopify App Store 公共发布：

### 安全与合规

- [ ] Admin 接口全部使用 Session Token 并绑定 token 中 shop。
- [ ] Storefront/事件接口有签名、限流、shop/session 绑定和滥用防护。
- [ ] 跨店、越权审批、会话枚举、订单信息探测测试全部通过。
- [ ] customers/data_request、customers/redact、shop/redact 端到端通过。
- [ ] 生产功能不依赖 Admin REST 或未公开 Shopify 端点，GraphQL 迁移回归通过。
- [ ] 隐私、条款、数据保留、AI 说明和停止联系入口可用。

### 核心产品

- [ ] 新商家可自助安装、同步、测试、预览、上线。
- [ ] 知识来源状态真实，上传文档能被检索并可删除。
- [ ] 商品推荐、加购、结账、订单、物流、政策和人工升级全流程通过。
- [ ] 人工可在 Inbox 接管、回复、关闭；消费者收到回复。
- [ ] 主动触达有频控、quiet hours、suppression 和真实 offer 校验。

### 数据与质量

- [ ] 不存在 converted 占位、mock 客户身份和错误命名的 conversion rate。
- [ ] 核心指标可下钻，随机抽样 100 条与原始事件对账 ≥ 99%。
- [ ] 回归题集 grounded answer ≥ 95%，严重幻觉为 0。
- [ ] 首响应、工具耗时、错误率、升级率、负反馈均有告警。

### 商业化与运营

- [ ] Shopify App Pricing 的试用、订阅、升级、降级、冻结、卸载验证通过。
- [ ] 用量即将耗尽和耗尽后的消费者/商家体验明确。
- [ ] 5–10 家设计伙伴连续 14 天无未解决 P0，P1 有明确处置。
- [ ] 支持邮箱、帮助中心、状态页、审核测试账号和演示视频准备完成。

---

## 14. 风险与应对

| 风险 | 影响 | 应对 |
| --- | --- | --- |
| 同时做 Chatbot、Helpdesk、Klaviyo 和 AI 店长导致范围失控 | 延迟上市且每条链路都不完整 | 首发只做 Shopify、站内 Chat、三类主动模板和 Inbox MVP |
| 主动触达过度 | 消费者反感、品牌投诉、商家卸载 | 默认低频、关闭记忆、quiet hours、负反馈自动暂停、holdout |
| AI 使用过期/错误商品与政策 | 信任受损和合规风险 | 数据源状态、发送前再校验、引用、冲突升级、回归题集 |
| 指标夸大 AI 收入 | 商家短期兴奋、长期不信任 | 透明 Attribution、对照组、指标说明、可下钻 |
| 人工升级没有人处理 | 比 AI 不回答更差 | 上线前强制配置渠道/营业时间/SLA；无人渠道不得宣称实时人工 |
| 多语言“能说但不够准” | 错误承诺或界面混乱 | 按语言维护 QA，只有完整 UI + 测试通过才对外声明 |
| 公共接口跨租户 | 严重数据泄露 | 把安全整改设为 Sprint 0 和 No-Go 硬门槛 |
| 小团队维护多渠道和第三方集成 | 运维成本失控 | 多渠道与第三方放 P2，先验证 Shopify 原生场景 |

---

## 15. 待产品负责人确认的决策

这些决策不阻塞本文的优先级，但应在 Sprint 1 前明确：

1. 首发市场与语言：北美英文优先，还是中文商家出海优先？
2. 首发是否允许主动 Email；若允许，采用何种同意来源、发信域名和退订策略？
3. 人工接管是实时 Web Chat，还是先做“异步 Inbox + Email 通知”的可兑现承诺？
4. 邀请制 Beta 是免费设计伙伴，还是从第一天使用 Shopify App Pricing 收费？
5. 默认自治级别是否为 Auto low-risk；哪些场景永远需要商家审批？
6. 7 天销售归因窗口是否适合目标品类；高客单品类是否需 14/30 天？
7. 首批明确不支持的店铺类型：复杂订阅、批发、成人、医疗、受监管商品等。

---

## 附录 A：代码核验重点

本 PRD 的“现状”主要依据以下代码与现有文档核验：

- Agent：`src/agent_core/sales_agent.py`、`service_agent.py`、`event_analysis_agent.py`、`router.py`
- 工具：`src/tools/`
- Gateway：`src/gateway/routers/`、`services/`、`middleware/jwt_session.py`
- 知识上传：`src/api/app.py` 的 `/admin/knowledge/upload`
- 当前 Shopify Admin：`customer-behavior-tracker/app/routes/app.*.tsx`
- 消费者 Chatbot：`customer-behavior-tracker/extensions/sales-agent-ui/`
- 行为 Pixel：`customer-behavior-tracker/extensions/behavior-pixel/src/index.ts`
- 既有基线：`产品功能说明文档.md`、`docs/PRD-phase2.md`、`docs/admin_dashboard_features.md`

## 附录 B：优先级总表

| 优先级 | 必须交付 |
| --- | --- |
| P0 | 安全租户隔离、Onboarding、Knowledge 真闭环、Agent 配置、Inbox 接管、Chat 基础体验、三类安全主动触达、可信 Analytics、稳定性、计费上架 |
| P1 | 售后动作、团队协作、富媒体、训练闭环、客户记忆、实验、多语言 QA、结构化推荐 |
| P2 | SMS/WhatsApp/完整 Email、多类卡片、AI 店长、第三方集成、其他平台、游戏化优惠 |
