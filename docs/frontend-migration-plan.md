# 前端迁移计划：Shopify App → openai_agents/frontend/

## Context

当前 Shopify App (/path/to/your/repos/customer-behavior-tracker) 和 AI 后端 (/path/to/your/repos/openai_agents) 是两个独立仓库。后端已有 Gateway 层重新实现了 Shopify App 中的大部分 API 代理逻辑（chat、chat-history、chat-approve、auth）。迁移目标：将 Shopify App 的前端代码移入 `frontend/`，删除 Gateway 已替代的后端代码，Pixel/扩展改为直接调 Gateway，Dashboard 改为调 Gateway API 读指标数据。

## 关键设计决策

1. **SSE 广播**：用 Python asyncio.Queue 实现 in-process 广播（与现有 Shopify App 的 EventEmitter 模式一致），后续可平滑迁移到 Redis pub/sub
2. **Webhook 处理**：保留在 Shopify App 内，改为转发到 Gateway（保留 Shopify SDK 的 HMAC 验证，避免在 Gateway 重复实现）
3. **CORS**：Gateway 添加 CORSMiddleware，Pixel 继续用 `text/plain` 绕预检
4. **Pixel 激活**：Gateway 新增 `/api/pixel/activate` 端点，Dashboard 调用它更新 pixel 的 `apiEndpoint` 为 Gateway URL

---

## Phase 1: 文件迁移 + 清理

把 `customer-behavior-tracker` 代码复制到 `frontend/`，删除 Gateway 已替代的文件。

### 复制到 `frontend/`

整个 `customer-behavior-tracker` 项目（除 node_modules、.git、build）→ `frontend/`

### 删除（Gateway 已替代）

| 文件 | Gateway 替代端点 |
|---|---|
| `app/routes/api.chat.ts` | `POST /api/chat` |
| `app/routes/api.chat-history.ts` | `GET /api/chat/history` |
| `app/routes/api.chat-approve.ts` | `POST /api/chat/approve` |

### 删除（功能移入 Gateway）

| 文件 | 说明 |
|---|---|
| `app/routes/api.events.ts` | Pixel 直接发 Gateway |
| `app/routes/api.stream.ts` | Gateway 提供 SSE metrics stream |
| `app/services/broadcaster.server.ts` | Gateway 内置广播 |
| `app/services/metrics.server.ts` | Gateway 内置指标聚合 |
| `app/services/pixel.server.ts` | Gateway `/api/pixel/activate` |

### Prisma schema 精简

`frontend/prisma/schema.prisma` 只保留 `Session` 模型（Shopify SDK 强依赖），删除 `VisitorSession`、`BehaviorEvent`、`MetricHourly`。

### 合并 .gitignore

在 `openai_agents/.gitignore` 中添加：`node_modules/`、`frontend/build/`、`frontend/.react-router/`、`frontend/.shopify/`

---

## Phase 2: Gateway 新增端点

### 2.1 新增 MySQL 表 + Alembic migration

**新建 `src/gateway/models/tracking.py`**：

- `VisitorSession` → `visitor_sessions` 表
- `BehaviorEvent` → `behavior_events` 表
- `MetricHourly` → `metrics_hourly` 表

字段与原 Prisma schema 一致，加上必要索引。

### 2.2 新增 Schemas

**新建 `src/gateway/schemas/tracking.py`**：

- `EventTrackRequest`：单事件上报（shop, visitor_id, event_type, + 可选 product/cart/checkout 字段）
- `MetricHourlyOut`：小时级指标输出
- `MetricsHourlyResponse`：指标查询响应
- `PixelActivateRequest`：pixel 激活请求

### 2.3 新增 Services

| 文件 | 功能 |
|---|---|
| `services/tracking_service.py` | 单事件入库（VisitorSession 查找/创建 + BehaviorEvent 插入 + recordMetric + broadcast） |
| `services/metrics_service.py` | MetricHourly upsert + 按 shop 查询最近 24h |
| `services/metrics_broadcaster.py` | asyncio.Queue 单例，subscribe/unsubscribe/broadcast |

### 2.4 新增 Router

**新建 `src/gateway/routers/metrics.py`**：

| 端点 | 方法 | JWT | 说明 |
|---|---|---|---|
| `/api/events/track` | POST | 跳过 | 单事件入库 + 指标聚合 + 广播 + 转发 Main App |
| `/api/metrics/hourly` | GET | 跳过 | 查询 MetricHourly（供 Dashboard） |
| `/api/metrics/stream` | GET (SSE) | 跳过 | 实时指标推送（供 Dashboard） |
| `/api/pixel/activate` | POST | 需要 | 更新 Pixel 的 apiEndpoint 设置 |

### 2.5 Gateway 基础设施修改

| 文件 | 修改 |
|---|---|
| `src/gateway/app.py` | 添加 CORSMiddleware（在 JWT 之前）+ 注册 metrics router |
| `src/gateway/middleware/jwt_session.py` | 白名单增加 `/api/events/track`、`/api/metrics/` |
| `src/gateway/alembic/env.py` | import tracking models |
| `src/config.py` | 增加 `GATEWAY_PUBLIC_URL` 环境变量 |

---

## Phase 3: 前端代码改造

### 3.1 Dashboard (`app/routes/app._index.tsx`)

- **loader**：从 Prisma 直读 → 改为 `fetch(GATEWAY_URL + '/api/metrics/hourly?shop=...')`
- **SSE**：从 `/api/stream` → 改为 `GATEWAY_URL + '/api/metrics/stream?shop=...'`
- **pixel 激活**：从 `ensurePixelActivated(admin, APP_URL)` → 改为 `fetch(GATEWAY_URL + '/api/pixel/activate', { shop_name, app_url: GATEWAY_URL })`
- **新增**：`frontend/app/utils/gateway.server.ts` 导出 `GATEWAY_URL` 常量

### 3.2 Webhook 处理器

所有 webhook handler 保留 `shopify.authenticate.webhook(request)` 验证，内部改为 `fetch(GATEWAY_URL + '/api/events/track', ...)`:

| 文件 | 改造 |
|---|---|
| `webhooks.orders.create.ts` | Prisma 写入 → POST Gateway `/api/events/track` |
| `webhooks.checkouts.create.ts` | 同上 |
| `webhooks.carts.update.ts` | 同上 |
| `webhooks.carts.create.ts` | 同上（或保留为 no-op） |
| `webhooks.app.uninstalled.ts` | POST Gateway `/api/auth/uninstalled` |

### 3.3 Pixel 扩展 (`extensions/behavior-pixel/src/index.js`)

- `/api/events` → `/api/events/track`（改 1 行）

### 3.4 Sales Agent UI (`extensions/sales-agent-ui/`)

- `sales-agent.js`：API 路径对齐 Gateway
  - `/api/chat-history` → `/api/chat/history`
  - `/api/chat-approve` → `/api/chat/approve`
  - `/api/v1/events/feedback` → `/api/events/feedback`（如 Gateway 暂不实现则延后）
- `sales-agent-embed.liquid`：默认 api_endpoint 改为 Gateway URL

---

## Phase 4: 验证

1. Gateway 启动后 `alembic upgrade head`，确认 3 张新表存在
2. POST `/api/events/track` 发送测试事件，确认 `behavior_events` + `metrics_hourly` 有数据
3. GET `/api/metrics/hourly?shop=xxx` 确认返回指标
4. EventSource 连接 `/api/metrics/stream?shop=xxx`，再 POST 事件，确认 SSE 推送
5. Shopify App 启动后 Dashboard 正常加载，指标从 Gateway 读取
6. Pixel 事件直达 Gateway，不经过 Shopify App
7. Chat 组件通过 Gateway 收发消息

---

## 新建文件清单

| 文件 | 用途 |
|---|---|
| `src/gateway/models/tracking.py` | 3 个 ORM 模型 |
| `src/gateway/schemas/tracking.py` | 请求/响应 schema |
| `src/gateway/services/tracking_service.py` | 事件入库 + 指标记录 |
| `src/gateway/services/metrics_service.py` | 指标聚合 + 查询 |
| `src/gateway/services/metrics_broadcaster.py` | SSE 广播单例 |
| `src/gateway/routers/metrics.py` | 4 个新端点 |
| `frontend/app/utils/gateway.server.ts` | GATEWAY_URL 常量 |

## 修改文件清单

| 文件 | 改动 |
|---|---|
| `src/gateway/app.py` | +CORS, +metrics router |
| `src/gateway/middleware/jwt_session.py` | 白名单扩展 |
| `src/gateway/alembic/env.py` | import tracking models |
| `src/config.py` | +GATEWAY_PUBLIC_URL |
| `frontend/app/routes/app._index.tsx` | loader 改调 Gateway API |
| `frontend/app/routes/webhooks.*` (5 个) | 改调 Gateway API |
| `frontend/extensions/behavior-pixel/src/index.js` | 路径改 `/api/events/track` |
| `frontend/extensions/sales-agent-ui/assets/sales-agent.js` | API 路径对齐 |
| `frontend/prisma/schema.prisma` | 只保留 Session |
| `.gitignore` | 加前端忽略规则 |

## 删除文件清单

| 文件 |
|---|
| `frontend/app/routes/api.chat.ts` |
| `frontend/app/routes/api.chat-history.ts` |
| `frontend/app/routes/api.chat-approve.ts` |
| `frontend/app/routes/api.events.ts` |
| `frontend/app/routes/api.stream.ts` |
| `frontend/app/services/metrics.server.ts` |
| `frontend/app/services/broadcaster.server.ts` |
| `frontend/app/services/pixel.server.ts` |
