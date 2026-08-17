# 微信渠道消息转发网关 — 项目汇报材料


## 1. 项目背景与目标

购物软件网页端有“用户 ↔ AI 购物 Agent”的实时对话。项目目标是：商家不必登录购物软件后台，在聊天软件（微信/企业微信）上就能：

- 实时查看用户与 Agent 的会话内容；
- 用户申请转人工时，直接在聊天软件里接管并回复，回复实时回到网页会话；
- 支持多个用户同时对话/转人工时，分别查看、分别回复。

项目约束：前端/后端业务不动，主要跑通双向渠道；四个候选渠道为 Instagram / Messenger / 微信 / WhatsApp，跑通其一即可。

## 2. 完成情况（结论先行）

| 渠道 | 状态 | 说明 |
|---|---|---|
| 企业微信自建应用（wecom） | ✅ 全链路跑通（推荐/生产方向） | 实时主动推送、双向回复、多会话路由、历史查看、订阅实时 |
| 微信个人订阅号（wechat） | ✅ 双向链路可演示 | 未认证订阅号无客服消息 API，采用被动回复降级，非实时 |
| WhatsApp / Messenger | 代码已实现适配器 | 未做端到端验证（Meta 侧账号/凭证未完成） |
| Instagram | 未实现 | 同 Messenger API 体系，后续可扩展 |

结论：按项目验收标准（四个候选渠道跑通其一即可），企业微信渠道已完整达标。

## 3. 总体架构

网页用户 POST /api/chat(SSE) -> 网关(8001) -> Agent 服务(9876)，消息落库 chat_messages；
镜像推送 -> 企业微信自建应用（商家）；商家回复 -> 回调 /webhook/wecom -> 解密注入网页会话。

两个 FastAPI 服务：

- Agent 服务（src/api/app.py，9876）：意图路由 + SalesAgent/ServiceAgent/OffTopicHandler，SSE 流式输出，human_handoff 事件表示转人工；
- 网关（src/gateway/app.py，8001）：聊天持久化、SSE 转发、接管状态机、渠道适配、商家命令解析。

渠道层抽象：ChannelAdapter 接口 + 注册表，微信/企业微信/WhatsApp/Messenger 各自实现，新增渠道不改核心逻辑。

## 4. 关键技术点（企业微信渠道）

### 4.1 双向通道

- 出站（网页 -> 商家）：调用企业微信 message/send 应用消息接口，可主动实时推送（无公众号 48 小时窗口限制，单成员 30 条/分钟、1000 条/小时）；
- 入站（商家 -> 网页）：企业微信把商家回复以 AES 加密 XML 推送到 POST /webhook/wecom（签名在 URL 参数 msg_signature/timestamp/nonce，body 为 <xml><Encrypt>…</Encrypt></xml>），网关解密校验后注入 chat_messages（role=assistant, agent_name=human），网页端历史接口即可见。

### 4.2 接管状态机

- pending：AI 已受理转人工，继续服务顾客，等待商家接入；
- active + ai_paused=true：商家接管中，AI 暂停，网页消息实时镜像；
- ended：接管结束，AI 恢复；
- 空闲 120 秒自动结束接管（TIMESTAMPDIFF 判断，避免跨小时误判）。

### 4.3 多会话能力（商家侧命令）

| 商家输入 | 效果 |
|---|---|
| 列表 | 转人工/接管 + 最近活跃会话 |
| 会话列表 [顾客] | 查看全部/指定顾客的会话 |
| 转人工请求列表 | 只列 pending 转人工（顾客、接管号、摘要） |
| 查看 #id / 历史 #id | 拉取该会话最近聊天记录 |
| 关注 #id / 取消关注 #id | 订阅/取消该会话实时内容 |
| #id 内容 | 定向接管并回复该会话 |
| 结束 #id | 结束接管，AI 恢复 |
| 监控 开/关 | 全局实时全量镜像开关 |

- 每条镜像带短码（[会话#id] 或 [接管#id]），多会话不混淆；
- 接管焦点：最近一次定向接管的会话成为裸回复默认目标，不串线；
- 新会话默认只发紧凑通知（顾客、会话号、开头 50 字），不刷屏；明细按需查看。

### 4.4 数据表

| 表 | 作用 |
|---|---|
| chat_messages | 全部聊天记录（user/message/tool/human 等） |
| bridge_conversation | 接管状态机（pending/active/ended + ai_paused） |
| merchant_channel_binding | 商家渠道到店铺映射 + 接管焦点 |
| conversation_ref | 会话短码、顾客标识、订阅标记 |
| shop_channel_config | 店铺级监控开关 |

## 5. 技术栈与环境

### 技术栈

- Python 3.14（WSL2 / Ubuntu）；
- FastAPI + uvicorn（两个服务）；
- SQLAlchemy 2（async）+ aiomysql + Alembic 迁移；
- OpenAI Agents SDK + litellm（LLM 路由；当前主模型 DeepSeek deepseek-chat）；
- httpx（SSE 转发、企业微信 API）、cryptography（回调 AES 解密）；
- Elasticsearch 8（商品/知识库检索）、Redis（会话缓存）；
- pytest + pytest-asyncio（测试）；
- 前端 React/Shopify（项目原有，本次未改）。

### 运行环境

- Windows 11 + WSL2 + Docker Desktop；
- Docker 容器：ai-mysql（3307）、ai-es（9200）、ai-redis（6379）；
- Cloudflare quick tunnel 提供开发期公网 HTTPS 回调地址（重启会变，需同步后台）；
- 企业微信后台配置：自建应用、可信 IP、接收消息回调（URL/Token/EncodingAESKey）、应用可见范围。

### 密钥管理

- 真实密钥（LLM Key、微信/企业微信 Secret 等）在 local_secrets.env（gitignored）；
- agent.env / gateway.env.local 为占位符模板，可安全分享。

## 6. 测试方法与验证结果

### 自动化测试

- 网关测试套件 111 项全部通过（真实 MySQL 测试库 chatbot_test，Agent 打桩）；
- 覆盖：消息持久化、SSE 转发、接管状态机、会话路由、聚焦回复、订阅开关、微信/企业微信回调加解密、签名校验等。

### 真实链路 E2E（已执行多轮）

- 模拟两个顾客与 Agent 各两轮对话（交错发送，/api/chat）；
- 两人分别说“请转人工” -> Agent 触发 human_handoff -> 自动生成 pending 接管并推送通知；
- 商家在企业微信真实输入命令：会话列表、转人工请求列表、关注 #id、#id 内容、裸回复、查看 #id、结束 #id；
- 每步核对：网关日志（message/send 200、Targeted pending takeover bound、Merchant reply injected）+ 数据库 + 网页历史 API。

### 已验证的关键结论

- 两个顾客同时对话/转人工，商家可分别查看完整历史、分别回复，不串线；
- 接管后商家裸回复跟随“接管焦点”，不会误入其他会话；
- 订阅某会话后只实时推送该会话；监控关闭时普通会话只发紧凑通知；
- 接管结束后历史仍可查（查看 #会话号）；
- 中文全程正常（出站/入站/落库/API）。

## 7. 已知限制与说明

- 个人微信没有官方“自由推送”通道：真正实时只能走企业微信（App 内）或公众号 48 小时客服窗口；个人订阅号只能被动回复降级（准实时）；
- 开发期回调地址为临时隧道域名，隧道重启后需同步后台 URL；生产需固定域名；
- 演示店铺 fanyue-test 未在店铺注册表登记，商品/知识库工具会报错，AI 兜底应答；不影响渠道链路；
- 网页端展示人工回复依赖前端轮询历史接口（未做实时推送，符合“不改前端”约束）；
- 企业微信自建应用需企业主体（未认证可开发，认证后上限更高）；个人订阅号无法获得客服消息/模板消息等高级权限。

## 8. 演示清单

- 企业微信收到“新会话”紧凑通知 -> 会话列表 -> 查看 #id 看到完整多轮对话；
- 两个顾客转人工 -> 转人工请求列表 -> #id 内容 分别接管回复 -> 网页历史出现 agent_name=human；
- 关注 #id 后模拟顾客发消息，商家实时收到；
- 结束 #id -> AI 恢复；
- 数据库/API 留证（chat_messages、/api/chat/history）。
