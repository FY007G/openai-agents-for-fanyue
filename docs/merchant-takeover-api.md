# 商家 App 触发接管 — 接口说明

> 面向「商家手机 App」的后端接口文档。商家通过手机 App 实时接管网页聊天会话：
> 网页对话镜像到商家渠道（Messenger / WhatsApp），商家在渠道上的回复注入回网页会话，
> 期间 AI 暂停、结束接管后 AI 恢复。

## 1. 整体流程

```
网页用户 ──聊天──▶ Agent（AI）
    ▲                    │ 镜像（接管中：网页消息 → 商家渠道）
    │                    ▼
    └── 商家回复 ◀── Webhook 注入 ◀── 商家手机 App（Messenger / WhatsApp）
```

1. 网页用户发起转人工（前端提交 → `POST /api/human-handoff` 落库）
2. **自动接管**：Agent 发出 `human_handoff` 事件时，系统自动为该会话创建**待绑定接管**（`channel=pending`，**AI 继续服务顾客直到商家接入**）——商家无需调任何 API
3. 商家 App 调 `GET /api/human-handoff` 拉取转人工申请列表
4. 商家点开某条申请 → `GET /api/chat/sessions/{id}/messages` 查看上下文；也可手动 `POST /api/bridge/takeover/start` 指定渠道触发接管（**AI 暂停**，网页消息开始镜像到商家渠道）
5. **懒绑定**：若走自动接管（pending），商家在任一渠道（微信/WhatsApp/Messenger）发第一条消息 → 系统自动绑定该渠道并暂停 AI、注入商家消息
6. 商家在渠道（如微信）回复 → 渠道 Webhook 反查会话 → 注入网页聊天记录（`agent_name=human`）
7. 接管结束 → `POST /api/bridge/takeover/end`（**AI 恢复**）

### 会话状态机

| 状态 | 含义 | AI 是否运行 |
|---|---|---|
| 无接管（默认） | 正常 AI 对话 | ✅ 运行 |
| `active` + `channel=pending` | 已受理转人工，等待商家接入（自动接管） | ✅ 继续运行（商家接入后才暂停，顾客不会干等） |
| `active` + 已绑定渠道 | 商家接管中 | ⛔ 暂停（`ai_paused=true`，默认）；`ai_paused=false` 为仅监听模式 |
| `ended` | 接管结束 | ✅ 恢复 |

## 2. 基础信息

- **Base URL**：
  - 本地：`http://localhost:8001`
  - 开发隧道：`https://<随机>.trycloudflare.com`（重启后变化，需在 FB 后台同步）
  - 生产：`https://你的网关域名`
- **鉴权**：本套接口均在 JWT 白名单内，**无需携带 Bearer token**（与 `/api/chat`、`/api/human-handoff` 一致）。
- **shop_name 归一化**：所有接口自动剥掉 `.myshopify.com` 后缀，传 `demo-store` 或 `demo-store.myshopify.com` 均可。

## 3. 接口列表

### 3.1 拉取转人工申请（接管入口）

```
GET /api/human-handoff
```

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `shop` | ✅ | — | 店铺名 |
| `days` | | 7 | 查询最近 N 天，1–90 |
| `page` | | 1 | 页码 |
| `page_size` | | 20 | 每页条数，1–100 |
| `session_id` | | — | 按会话精确过滤 |

**响应**：

```json
{
  "items": [{
    "id": 1,
    "session_id": "session-abc",
    "customer_id": null,
    "customer_email": "buyer@example.com",
    "reason": "价格咨询",
    "urgency": "high",
    "summary": "客户想了解退货运费",
    "reply_language": "zh",
    "agent_name": "SalesAgent",
    "created_at": "2026-08-09T10:00:00"
  }],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

### 3.2 查看会话聊天记录（商家上下文）

```
GET /api/chat/sessions/{session_id}/messages?shop_name=<shop>&limit=50&offset=0
```

**响应**（`messages` 按时间正序）：

```json
{
  "session_id": "session-abc",
  "messages": [{
    "role": "user",
    "content": "请问退货运费怎么算？",
    "agent_name": null,
    "tool_name": null,
    "created_at": "2026-08-09T10:00:00"
  }, {
    "role": "assistant",
    "content": "很高兴为您解答～",
    "agent_name": "SalesAgent",
    "tool_name": null,
    "created_at": "2026-08-09T10:00:01"
  }]
}
```

`role` 取值：`user`（网页用户）、`assistant`（AI 或商家接管回复）。**`agent_name=human` 表示该条是商家自己的接管回复**，可在 App 内用不同样式区分。

> 等价接口：`GET /api/chat/history?session_id=<id>&shop_name=<shop>`（同返回结构）。
> 会话列表：`GET /api/chat/sessions?shop_name=<shop>&limit=50&offset=0`。

### 3.3 触发接管

```
POST /api/bridge/takeover/start
Content-Type: application/json
```

**请求体**：

| 字段 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `shop_name` | ✅ | — | 店铺名 |
| `session_id` | ✅ | — | 网页会话 ID |
| `channel` | ✅ | — | 商家渠道：`messenger` / `whatsapp` |
| `channel_recipient_id` | ✅ | — | 商家在渠道上的会话 ID（见 §4） |
| `ai_paused` | | `true` | `true`=AI 暂停、商家接管；`false`=仅监听 |
| `summary` | | — | 转人工摘要，会作为接管提示先发给商家 |

**示例**：

```json
{
  "shop_name": "demo-store",
  "session_id": "session-abc",
  "channel": "messenger",
  "channel_recipient_id": "psid-1234567890",
  "ai_paused": true,
  "summary": "客户想了解退货运费"
}
```

**响应**：

```json
{
  "id": 3,
  "shop_name": "demo-store",
  "session_id": "session-abc",
  "channel": "messenger",
  "channel_recipient_id": "psid-1234567890",
  "status": "active",
  "ai_paused": true
}
```

行为说明：
- **幂等**：同一会话已有 `active` 接管时，重复调用仅更新渠道信息，不产生新记录。
- **自动接管优先**：Agent 发出 `human_handoff` 事件后系统已自动创建待绑定接管（`channel=pending`），本接口通常无需调用；只有当需要**手动指定渠道**、或接管被商家用其他渠道抢先绑定时才需要。
- 接管建立后，系统会向商家渠道推送一条接管提示（包含 `summary`），商家手机上立即可见。
- 此后网页用户发消息 → 镜像给商家渠道（带 `用户: ` 前缀）→ AI 跳过。

### 3.4 查询接管状态

```
GET /api/bridge/status?shop_name=<shop>&session_id=<session_id>
```

**响应**（无接管时）：

```json
{ "active": false, "status": "none", "ai_paused": false }
```

**响应**（接管中）：

```json
{
  "active": true,
  "id": 3,
  "status": "active",
  "ai_paused": true,
  "channel": "messenger",
  "channel_recipient_id": "psid-1234567890",
  "created_at": "2026-08-09T10:05:00"
}
```

### 3.5 结束接管

```
POST /api/bridge/takeover/end
Content-Type: application/json
```

**请求体**：`{ "shop_name": "demo-store", "session_id": "session-abc" }`

**响应**：

```json
{ "status": "ended", "ai_paused": false }
```

- 结束接管后 AI 恢复：网页用户后续消息重新走 Agent。
- 会话无活跃接管时返回 `404 {"detail":"No active takeover for this session"}`。

## 4. 渠道侧行为（镜像 / 注入 / 去重）

- **channel 取值**：当前已实现 `wecom`（企业微信自建应用，实时推送）、`wechat`（公众号，个人订阅号降级模式可演示）、`messenger`、`whatsapp`；后续扩展 `instagram`（同一套接口，无需改动）。
- **channel_recipient_id**：商家在渠道上的会话标识。
  - 微信：商家微信号关注公众号后的 **openid**（webhook 日志可查）
  - Messenger：商家 FB 用户与 Page 对话的 **PSID**（Page-Scoped ID）
  - WhatsApp：商家 **手机号**（如 `8613800138000`）
- **自动接管（懒绑定）**：`human_handoff` 事件自动创建 `channel=pending` 的接管，**AI 保持运行**直到商家接入；商家在任一渠道发第一条消息时，系统按“渠道身份 → 店铺”映射绑定该店铺的待接管并暂停 AI、注入商家消息，无需手动指定渠道。未登记过渠道身份时回退为全局 FIFO（仅适合单商家演示，日志会告警）。
- **外向镜像**：接管中，网页每条消息推给商家渠道，格式为 `用户: <内容>` / `AI: <内容>`；接管提示无前缀。
- **内向注入**：商家在渠道回复 → 渠道 Webhook → 反查 `active` 接管 → 以 `role=assistant, agent_name=human` 写入网页会话。网页端通过历史接口即可看到真人回复。
- **消息去重**：渠道 Webhook 可能重投，按渠道消息 ID（微信 `MsgId` / Messenger `mid` / WhatsApp `wamid`）在 10 分钟窗口内去重。
- **多会话路由（[#id] 短码）**：每条镜像/接管提示都带会话短码 `[#id]`（即 bridge 记录的自增 id）。商家可用命令定向操作：
  - `#28 内容` → 定向回复/接管第 28 号会话（待接管的会话会先绑定再回复）；
  - `列表` / `list` → 查看当前接管中/待接管的会话清单（含短码、顾客、摘要）；
  - `结束 #28` / `#28 结束` → 结束指定接管，AI 恢复。
  - 不带短码的普通回复保持兼容行为：优先进入最近一条活跃接管。
- **随时查看任意会话（conversation_ref 短码）**：每个会话（无论是否转人工）在首次消息落库时自动获得会话短码 `[会话#id]`。商家可：
  - `查看 #12` / `历史 #12` → 拉取该会话最近 20 条聊天记录推送到渠道（也兼容接管短码 `#bridge.id`）；
  - `列表` 会额外列出「最近活跃会话」区（短码、session_id、最后消息时间）。
- **新会话紧凑通知（默认视图）**：顾客首次开启会话时，商家收到一条紧凑通知
  `【新会话 #id】顾客 xxx 与 Agent 开启会话 / 内容: <开头50字>`，而不是整段会话流，
  避免多顾客同时对话时刷屏。需要明细时用 `查看 #id` / `关注 #id`。
- **监控模式（实时全程镜像，可选）**：`监控 开` / `监控 关`（店铺级开关，存 `shop_channel_config`）。开启后，未转人工会话的每条用户/AI 消息都会实时镜像到商家渠道，前缀为 `[会话#id] 用户:` / `[会话#id] AI:`；转人工/接管会话仍走既有接管镜像，避免重复。关闭后只保留新会话紧凑通知与转人工通知。
- **会话列表与订阅**：
  - `会话列表` → 最近 20 个活跃会话（编号、顾客、最后消息时间）；
  - `会话列表 <顾客>` → 按顾客过滤，查看该顾客开过的所有会话；
  - `关注 #12` / `实时 #12` → 订阅该会话的实时内容（不开启全局监控也能看到）；
  - `取消关注 #12` → 取消订阅。
- **接管焦点**：商家最近一次定向接管的会话成为**裸回复默认目标**（如 `#33 内容` 后，直接回复会进入 #33），直到切换目标或 `结束 #33`；避免多接管时回复串线。
- **转人工请求列表**：`转人工请求列表` / `pending` → 单独列出当前 pending 的转人工请求（顾客、接管编号、摘要），与普通会话列表分离。
- **新转人工自动通知**：Agent 发出 `human_handoff` 自动创建 pending 接管时，会向该店铺已登记的商家渠道推送 `【新转人工 #id】顾客/摘要…`，商家无需先发消息即可知道有新请求。
- **企业微信自建应用（wecom，推荐用于生产）**：`send_text` 调用 `message/send` 应用消息接口，可**实时主动推送**（无 48 小时客服窗口限制，单成员 30 条/分钟、1000 条/小时，日总量为账号上限×200 人次）。商家回复经 `POST /webhook/wecom` 回调（AES 加密 XML + `msg_signature` 校验）注入网页会话。`channel_recipient_id` 填商家的企业微信 **userid**。配置项：`WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_APP_SECRET / WECOM_TOKEN / WECOM_ENCODING_AES_KEY`（见 [gateway.env.local](../gateway.env.local)）。回调 URL 必须是域名（开发期可用 Cloudflare 隧道），不能是纯 IP。
- **公众号（wechat）继续保留**：个人订阅号降级模式（被动回复队列）仍可用于演示“双向链路已跑通”，生产建议切换到 `wecom` 或认证服务号。
- **微信降级模式（未认证个人订阅号）**：`custom/send` 客服消息对未认证账号不可用（返回 48001）。启用 `WECHAT_FORCE_FALLBACK=1` 后，镜像消息进入队列，在商家下次发消息时通过**被动回复**（基础接口，必可用）一并送达。升级认证服务号（300 元/年）后可将该值改回 `0` 走实时客服消息。
- **微信降级模式不是实时推送**：队列中的网页消息要等商家下次主动发消息时才会被被动回复带出，且受 5 秒应答窗口和内容长度限制，属于“准实时/拉取式”。若要求真正实时，需认证服务号，或改用 WhatsApp / Messenger。
- **Meta webhook 签名**：`MESSENGER_APP_SECRET` / `WHATSAPP_APP_SECRET` 配置后，webhook POST 会校验 `X-Hub-Signature-256`；留空则跳过校验（仅限本地开发）。

## 5. 完整调用示例（curl）

```bash
BASE=http://localhost:8001

# 1) 商家 App：拉取转人工申请
curl -s "$BASE/api/human-handoff?shop=demo-store"

# 2) 商家 App：查看该会话上下文
curl -s "$BASE/api/chat/sessions/session-abc/messages?shop_name=demo-store&limit=50"

# 3) 商家 App：触发接管（AI 暂停）
curl -s -X POST "$BASE/api/bridge/takeover/start" -H "Content-Type: application/json" \
  -d '{"shop_name":"demo-store","session_id":"session-abc","channel":"messenger","channel_recipient_id":"psid-1234567890","ai_paused":true,"summary":"客户想了解退货运费"}'

# 4) 网页用户发消息 → 镜像到商家 Messenger（AI 跳过），商家在 Messenger 回复
#    → Webhook 自动注入网页会话，无需商家 App 额外调用

# 5) 商家 App：查询接管状态
curl -s "$BASE/api/bridge/status?shop_name=demo-store&session_id=session-abc"

# 6) 商家 App：结束接管（AI 恢复）
curl -s -X POST "$BASE/api/bridge/takeover/end" -H "Content-Type: application/json" \
  -d '{"shop_name":"demo-store","session_id":"session-abc"}'
```

## 6. 当前限制

- **镜像依赖渠道凭证**：`MESSENGER_PAGE_ACCESS_TOKEN` / `WHATSAPP_ACCESS_TOKEN` / `WECHAT_APP_ID`+`WECHAT_APP_SECRET`（[gateway.env.local](../gateway.env.local)）。未配置时镜像优雅降级（仅记日志、不阻塞网页对话）。微信未认证订阅号另有被动回复降级（见 §4）。
- **网页端实时性**：商家回复目前依赖网页前端轮询历史接口展示，未做服务端实时推送（按"不改前端"原则）。
- **开发隧道**：trycloudflare 域名随机且重启后变化，FB 后台 Webhook 订阅需同步更新；正式上线建议用固定域名。
