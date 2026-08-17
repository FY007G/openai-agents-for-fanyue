# Python v1 后端重写方案

## Context

当前 Go 后端（chatbot-api）功能臃肿，包含 OpenIM、订阅计费、ES 同步等大量模块。AI 服务已改为 SSE 流式响应（openai_agents），不再需要 OpenIM 中转。v1 目标：极简网关层，只做 **SSE 聊天转发+落盘** 和 **Shopify OAuth**，放在 openai_agents 仓库内（`src/gateway/`）。

## 架构

```
前端 ←──SSE──→ gateway (FastAPI) ←──SSE──→ agents (FastAPI /chat)
                   │
                   └── MySQL（消息落盘 + shops 表）
```

同一个仓库，两个独立 FastAPI app，共享 `src/external/` 和 `src/config.py`。

## 技术栈

- **FastAPI** — SSE 原生支持，和 agents 侧一致
- **SQLAlchemy 2.0 + aiomysql** — 异步 ORM，连接现有 MySQL（和 agents 侧一致）
- **httpx** — 异步 SSE 转发
- **Pydantic v2** — 请求/响应模型
- **PyJWT** — Shopify session token 验证

## 项目结构

在 openai_agents 仓库内新增 `src/gateway/`：

```
openai_agents/src/
├── agents/              # 现有 AI 代码（不动）
├── api/                 # 现有 AI SSE 端点（不动）
├── external/            # 共享：shop_registry.py, shop_settings.py（复用）
├── config.py            # 共享配置（扩展新字段）
│
└── gateway/             # ★ 新增：后端网关
    ├── __init__.py
    ├── app.py           # FastAPI app 入口 + 路由挂载
    ├── database.py      # SQLAlchemy async engine + session（独立于 agents 的 aiomysql pool）
    ├── models/
    │   ├── __init__.py
    │   └── chat_message.py  # ChatMessage ORM
    ├── schemas/
    │   ├── __init__.py
    │   ├── chat.py      # ChatRequest, ChatHistoryResponse 等
    │   └── auth.py      # Auth 相关 schema
    ├── routers/
    │   ├── __init__.py
    │   ├── chat.py      # /api/chat, /api/chat/history, /api/chat/sessions 等
    │   └── auth.py      # /api/auth/*
    ├── services/
    │   ├── __init__.py
    │   ├── agent_client.py  # httpx SSE 转发到 agents /chat
    │   └── chat_service.py  # 消息落盘 + 历史查询
    └── middleware/
        ├── __init__.py
        └── jwt_session.py   # Shopify JWT 验证
```

**启动方式：** `src/gateway/app.py` 是独立 FastAPI app，通过 `uvicorn src.gateway.app:app` 启动。和 agents app 可以部署为同一镜像的两个进程，也可以拆成两个 Cloud Run service。

## 数据库表设计

gateway 需要写入 3 张表：`shops`、`chatbot_settings` 复用 Go 仓库的表结构和写入逻辑，`chat_messages` 为新增表。

### 1. `shops` 表 — 复用现有表结构，gateway 实现写入

**写入场景：** Shopify OAuth 流程（/auth/begin、/auth/uninstalled）需要写入/更新 shops 表。

**复用方式：** 表结构与 Go 仓库 `dao/shop.go` 中的 `Shop` struct 完全一致，不新增不修改字段。gateway 实现以下写入操作：
- `Upsert` — OAuth 时保存 shop（name, domain, email, info, access_token, scope, is_active）
- `Deactive` — 卸载时标记 is_active=false

读取侧：agents 的 `ShopRegistry` 已有读 shops 表的逻辑，gateway 不重复实现读取，OAuth 验证时直接复用 `src/external/shop_registry.py`。

### 2. `chatbot_settings` 表 — 复用现有表结构，gateway 实现写入

**写入场景：** 商家在管理后台修改聊天机器人配置（头像、欢迎语、主题色、预设问题等）。

**复用方式：** 表结构与 Go 仓库 `dao/chatbot_setting.go` 中的 `ChatbotSetting` struct 完全一致。gateway 实现以下写入操作：
- `Upsert` — 保存/更新 chatbot_setting
- `FindByShopName` — 按 shop_name 查询设置

读取侧：agents 的 `ShopSettingsStore`（`src/external/shop_settings.py`）已有读 chatbot_settings 的逻辑，gateway 写入后 agents 自动能读到最新配置。

**需要新增的 API：**

| Method | Path | Auth | 说明 |
|---|---|---|---|
| POST | /api/chatbot/setting | Yes | 保存/更新 chatbot 设置 |
| GET | /api/chatbot/setting | Yes | 获取 chatbot 设置 |

### 3. `chat_messages` 表 — 新增

```sql
CREATE TABLE chat_messages (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    shop_name   VARCHAR(255) NOT NULL,
    session_id  VARCHAR(255) NOT NULL,      -- = customer_id
    role        VARCHAR(50) NOT NULL,        -- user / assistant / tool_call / tool_result / handoff / product_cards / discount_card / review_card / bundle_card / add_to_cart / checkout / human_handoff / approval_required
    content     TEXT,                        -- 事件 data 的 JSON 字符串
    agent_name  VARCHAR(100),               -- 来自 message 事件的 agent 字段
    tool_name   VARCHAR(100),               -- 来自 tool_call 事件的 tool 字段
    created_at  DATETIME(3) DEFAULT CURRENT_TIMESTAMP(3),
    INDEX idx_shop_session (shop_name, session_id),
    INDEX idx_shop_created (shop_name, created_at)
);
```

**设计要点：**
- `role` 字段覆盖所有 SSE event type，统一存储
- `content` 存完整的 `data` JSON，前端和看板可以解析
- `session_id = customer_id`，前端驱动
- 不拆多表，一张表搞定所有事件类型，查询简单

## API 设计

### Chat 路由

| Method | Path | Auth | 说明 |
|---|---|---|---|
| POST | /api/chat | No | SSE 聊天，转发到 agents /chat |
| GET | /api/chat/history | No | 查询聊天记录（前端刷新恢复） |
| POST | /api/chat/approve | No | HITL 审批，转发到 agents |
| POST | /api/chat/sync-cart | No | 购物车同步，转发到 agents |

### Auth 路由

| Method | Path | Auth | 说明 |
|---|---|---|---|
| POST | /api/auth/begin | Yes | Shopify OAuth token 交换 |
| POST | /api/auth/uninstalled | No | 商家卸载处理 |

### Chatbot Setting 路由

| Method | Path | Auth | 说明 |
|---|---|---|---|
| POST | /api/chatbot/setting | Yes | 保存/更新 chatbot 设置 |
| GET | /api/chatbot/setting | Yes | 获取 chatbot 设置 |

### 管理后台（Shopify JWT 认证）

| Method | Path | Auth | 说明 |
|---|---|---|---|
| GET | /api/chat/sessions | Yes | 列出商家下所有会话 |
| GET | /api/chat/sessions/{session_id}/messages | Yes | 查看会话完整消息 |

### 其他

| Method | Path | Auth | 说明 |
|---|---|---|---|
| GET | /health | No | 服务健康检查 |

## 核心流程详细设计

### 1. POST /api/chat（SSE 聊天转发 + 落盘）

```
前端 POST /api/chat
  body: { message, session_id(=customer_id), shop_name, customer_email, language }

gateway 处理:
  1. 写入 user 消息到 chat_messages（role="user", content=message）
  2. 构造请求转发到 agents:
     POST {AGENTS_URL}/chat
     body: { message, session_id, shop_name, customer_id=session_id, customer_email, language }
  3. 用 httpx stream + aiter_lines() 逐行读取 SSE
  4. 解析每个 SSE 事件:
     - event: text          → 直接透传（不落盘，token 级别）
     - event: tool_call     → 透传 + 落盘(role="tool_call", tool_name=..., content=data_json)
     - event: tool_result   → 透传 + 落盘(role="tool_result", content=data_json)
     - event: message       → 透传 + 落盘(role="assistant", agent_name=..., content=data_json)
     - event: product_cards → 透传 + 落盘(role="product_cards", content=data_json)
     - event: handoff       → 透传 + 落盘(role="handoff", content=data_json)
     - event: discount_card / review_card / bundle_card / add_to_cart / checkout / human_handoff / approval_required → 透传 + 落盘
     - event: done / error  → 透传（不落盘）
  5. 流结束
```

**关键实现细节：**
- SSE 解析：逐行读取，`event:` 行提取事件类型，`data:` 行提取数据
- 落盘时机：每个完整事件（event+data 对）解析后立即 INSERT
- `text` 事件不落盘（token 级别，太碎），`message` 事件才是完整回复
- 错误处理：agents 不可用时返回 `event: error` SSE 事件

### 2. GET /api/chat/history

```
查询参数: session_id, shop_name, limit=50, offset=0
响应: { session_id, messages: [{role, content, agent_name, tool_name, created_at}] }
```

### 3. Shopify OAuth（移植 Go 逻辑）

**POST /api/auth/begin：**
1. 从 JWT session token 提取 shop name
2. 查 MySQL shops 表，检查是否有有效 access_token
3. 有 → 验证 token 有效性（调用 Shopify Shop API）
4. 有且有效 → 返回 OK
5. 无或失效 → 用 session token 换 access_token（Token Exchange Grant）
6. 保存到 shops 表（upsert）
7. 注册 PRODUCTS_UPDATE webhook

**POST /api/auth/uninstalled：**
1. 标记 shop 为 inactive

### 4. JWT 中间件

移植 Go 的 `jwt_session.go` 逻辑：
- 解析 Bearer token
- JWT HS256 签名验证（用 Shopify App Secret）
- 验证 `aud == App.ApiKey`、`iss` 包含 `.myshopify.com/admin`
- 从 `dest` 提取 shop name，存入 request state
- 白名单路径跳过验证（/auth/uninstalled, /chat, /health 等）
- 管理后台接口（/chat/sessions）也用 Shopify JWT

## 复用现有代码

| 现有模块 | 用途 | gateway 如何用 |
|---|---|---|
| `src/external/shop_registry.py` | 读 shops 表获取 Shopify credentials | OAuth 中检查 shop 是否存在、验证 token |
| `src/external/shop_settings.py` | 读 chatbot_settings 表 | gateway 也写 chatbot_settings，agents 读取 |
| `src/config.py` | 环境变量配置 | 扩展 GATEWAY_PORT、AGENTS_URL 等字段 |
| `src/external/redis_client.py` | Redis 客户端 | 暂不使用 |

## 与 agents 的关系

| 职责 | gateway | agents |
|---|---|---|
| AI 推理 | ❌ 只转发 | ✅ Agent 运行 |
| 消息落盘 | ✅ 写 MySQL | ❌ |
| 聊天历史查询 | ✅ 从 MySQL 读 | ❌（其 SQLite 是 SDK 内部用） |
| Shopify OAuth | ✅ | ❌ |
| Shop credentials | 写 shops 表 | 读 shops 表 |
| Chatbot settings | 写 chatbot_settings 表 | 读 chatbot_settings 表 |
| Session 管理 | ❌ 不管 | ✅ 自己管（Redis/SQLite） |

**关键约定：** `session_id = customer_id`，前端生成，两个服务用同一个值。agents 管会话状态，gateway 用它做消息落盘的分区键。

## 实现步骤

1. **项目骨架** — 创建 `src/gateway/` 目录结构、config 扩展、database.py、app.py
2. **数据库模型** — Shop（映射现有表）+ ChatbotSetting（映射现有表）+ ChatMessage（新表），用 Alembic 生成迁移
3. **JWT 中间件** — 移植 Shopify session token 验证
4. **Auth 路由** — /auth/begin（写入 shops 表）, /auth/uninstalled（更新 shops 表）
5. **Chatbot Setting 路由** — /chatbot/setting（读写 chatbot_settings 表）
6. **Chat 核心路由** — /chat（SSE 转发+落盘）、/chat/history
7. **管理后台接口** — /chat/sessions 列表、/chat/sessions/{id}/messages
8. **透传接口** — /chat/approve、/chat/sync-cart
9. **Docker + 部署配置**

## 验证方式

1. `POST /api/chat` — 发消息，前端收到 SSE 流，MySQL 中有 user + assistant + tool 事件
2. `GET /api/chat/history` — 刷新后能恢复聊天记录
3. `POST /api/auth/begin` — 新商家安装，shops 表有记录
4. `GET /api/chat/sessions` — 管理后台能看到会话列表
