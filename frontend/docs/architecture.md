# 前后端交互全景图（给后端同学的全栈转型指南）

> 目标读者：有后端开发经验，正在学习前端 / 全栈。
>
> 阅读方式：先看"心智模型对照表"，把每个前端概念映射到你熟悉的后端概念，再按"三条前后端交互通路"依次精读对应源码。

---

## 0. 先看结论：这个项目到底在干嘛

这是一个 Shopify 嵌入式应用，用来**采集并展示店铺访客的行为数据**（浏览、加购、下单等）。

它同时扮演 3 个角色：

1. **数据采集器**：在店铺前台（买家看到的页面）注入一段 JS，把 `page_view / product_view / add_to_cart / checkout_start / purchase` 等事件实时回传到自家服务器。
2. **后台管理应用**：给商家一个嵌入在 Shopify Admin 里的仪表盘，展示小时级聚合指标、转化漏斗、趋势图，并支持 SSE 实时刷新。
3. **Webhook 消费者**：接收 Shopify 服务器发来的订单/购物车/结账事件，作为兜底数据源（前端 JS 可能被拦截，但 webhook 一定会到）。

一个合格的心智模型：

```
Shopify 店铺前台        Shopify Admin (iframe)        Shopify 服务器
   (买家浏览器)            (商家浏览器)                  (官方后端)
        │                       │                            │
        │ JS 采集               │ 页面请求 + SSE              │ Webhook POST
        │ POST /api/events      │ GET / (loader)              │ POST /webhooks/*
        ▼                       ▼                            ▼
  ┌──────────────────────────────────────────────────────────────┐
  │                   本项目 (Node / React Router)                │
  │                                                              │
  │   [Web Pixel] ──► /api/events ──┐                            │
  │                                 ├──► recordMetric() ──┐      │
  │   [Webhook]  ──► /webhooks/*  ──┘        │             │      │
  │                                          ▼             ▼      │
  │                                  MetricHourly 表   Broadcaster│
  │                                          ▲             │      │
  │                                          │             ▼      │
  │   [Dashboard] ◄── loader (SSR) ──────────┘    /api/stream(SSE)│
  │              ◄── EventSource 实时 push ─────────────┘         │
  └──────────────────────────────────────────────────────────────┘
                                │
                                ▼
                         SQLite (Prisma)
```

---

## 1. 心智模型对照表（后端 → 全栈）

| 前端 / 全栈概念 | 本项目对应文件 | 类比后端 |
|---|---|---|
| **React Router framework (v7)** | `react-router.config.ts`、`app/routes/` | 带路由的 Web 框架（类似 Spring Boot / FastAPI），但**同时负责渲染 HTML**。 |
| **File-based routing** | `app/routes.ts` 调 `flatRoutes()` | 文件名即 URL，类似 Next.js；约等于"注解扫描"自动注册 controller。 |
| **`loader` 函数** | `app/routes/app._index.tsx` 里的 `export async function loader` | 相当于 **HTTP GET controller**。只在服务端跑，返回 JSON，**同时**会被用来做首屏 SSR。 |
| **`action` 函数** | `app/routes/api.events.ts` 里的 `export async function action` | 相当于 **HTTP POST/PUT/DELETE controller**。表单提交或 `fetch` 非 GET 会命中它。 |
| **SSR（服务端渲染）** | `app/entry.server.tsx` | 用户请求 HTML 页面时，Node 先跑 `loader` 拿数据，再把 React 组件渲成 HTML 字符串返回。**首屏不是空白 SPA**。 |
| **Hydration（水合）** | 自动完成 | HTML 到达浏览器后，React 在客户端"接管" DOM，变成可交互 SPA。浏览器端会**再跑一次组件函数**（但不会再跑 loader）。 |
| **`useLoaderData()`** | `Dashboard()` 组件里 | 组件直接拿到 loader 返回值，**不用自己写 fetch**。等价于后端模板引擎把数据注入视图。 |
| **`useRevalidator()`** | Dashboard 里每 10s 调一次 | 触发 React Router **重新跑当前页的 loader**，刷新数据。等价于 "SWR 手动 revalidate"。 |
| **Server Component vs Client Component** | 本项目用 SSR + Client Hydration，不是 RSC | loader 是纯服务端；组件函数在两边都会跑。**千万别在组件函数顶层访问 `window` / `document` / Prisma**。 |
| **`*.server.ts` 后缀** | `app/shopify.server.ts`、`app/db.server.ts`、`app/services/*.server.ts` | React Router 编译时强制这些文件**不会被打进浏览器 bundle**，可放密钥、Prisma 客户端等。相当于后端"只允许服务端模块"。 |
| **Vite** | `vite.config.ts` | 前端的构建工具 + dev server。相当于 webpack 替代品，但主要在 dev 模式下直接给浏览器吐 ES modules，HMR 极快。 |
| **SSE (Server-Sent Events)** | `api.stream.ts` + 浏览器 `EventSource` | 服务器单向推给浏览器的长连接。比 WebSocket 简单，HTTP/1.1 长连接 + `text/event-stream`。 |
| **Web Pixel Extension** | `extensions/behavior-pixel/` | Shopify 提供的**沙箱化 JS 运行时**，跑在店铺前台，但不能直接访问 `document`。通过 `analytics.subscribe()` 订阅买家事件。 |
| **Webhook** | `app/routes/webhooks.*.ts` | Shopify 服务器到你的服务器的 HTTP POST，签名由 `shopify.authenticate.webhook()` 校验。你用 Spring 写过的 `@PostMapping` + HMAC 校验就是这个。 |
| **Prisma** | `prisma/schema.prisma`、`app/db.server.ts` | TypeScript 版 MyBatis / JPA。`schema.prisma` 同时是 DDL 和 ORM 映射。 |
| **App Bridge** | `app/routes/app.tsx` 里的 `<script src=".../app-bridge.js">` | Shopify 提供的 JS SDK，让嵌在 Admin iframe 里的应用能调父窗口（跳转、Toast 等）。 |

---

## 2. 三条前后端交互通路

这个项目的"前端"其实有 **3 种截然不同的前端**，每种的"后端"通路也不一样。先把它们分开，再各个击破。

### 2.1 通路 A：买家前台（Web Pixel） → `/api/events`

**场景**：消费者在店铺里浏览商品、加购、结账，我们要把这些行为实时传回自己的服务器。

**角色**：
- 前端：`extensions/behavior-pixel/src/index.js`（Web Pixel，跑在**买家浏览器**的沙箱里）
- 后端：`app/routes/api.events.ts`

**流程**（文字版时序图）：

```
买家浏览器 (Web Pixel sandbox)        本项目服务器                  SQLite
──────────────────────────            ────────────────              ───────

[买家点开商品页]
  │
  ▼
analytics.subscribe("product_viewed", cb)  ← 由 Shopify Pixel runtime 触发
  │
  ├─ 生成/读 visitorId (cookie: _bt_visitor_id)
  │
  ▼
fetch POST ${apiEndpoint}/api/events
  Content-Type: text/plain  ← ★ 故意用 text/plain 绕 CORS 预检
  body: {
    shop, visitorId, eventType:"product_view",
    productId, variantId, value, currency,
    pageUrl, referrer, userAgent, occurredAt
  }
                                           │
                                           ▼
                                 action({ request }) in api.events.ts
                                           │
                                           │ 1. request.text() → JSON.parse
                                           │ 2. 查 VisitorSession (sessionId / visitorId)
                                           │    不存在则 create
                                           │ 3. prisma.behaviorEvent.create(...)  ──────► BehaviorEvent
                                           │ 4. prisma.visitorSession.update(lastActiveAt)
                                           │ 5. recordMetric({ shop, eventType, value })
                                           │       ├── prisma.metricHourly.upsert  ─────► MetricHourly
                                           │       └── publish() 进程内 EventEmitter
                                           ▼
                                 jsonWithCors({ success, eventId, sessionId })
                                           │
◄──────────────────────────────────────────┘
(pixel 端 catch 后丢弃；一路 fire-and-forget)
```

**关键点（全栈要领）**：

1. **为什么 Web Pixel 用 `Content-Type: text/plain`？**
   浏览器对"非简单请求"会先发 OPTIONS 预检（CORS preflight）。`application/json` 属于非简单；`text/plain` 属于简单请求，直接发 POST，省一次往返。后端依然 `request.text()` 再 `JSON.parse`。见 `extensions/behavior-pixel/src/index.js` 第 25 行注释。

2. **CORS 在两个地方都要处理**：
   - dev 下：`vite.config.ts` 的 `corsPlugin()` 给所有 `/api/*` 路径加 `Access-Control-Allow-Origin: *`。**但这个插件只在 `vite dev` 时生效**。
   - prod 下：`app/utils/cors.server.ts` 的 `jsonWithCors` / `corsPreflight` 在每个 API 路由里显式加 CORS 头。
   这是全栈常见坑：dev 一切正常，上线 CORS 炸裂。

3. **Web Pixel 的沙箱是真沙箱**：
   `runtime_context = "strict"`（见 `shopify.extension.toml`），你拿不到 `window`/`document`。`init.context.document.location.href` 这种东西是 Shopify 注入的**镜像对象**，只读。这跟写业务 JS 很不一样。

4. **apiEndpoint 怎么配到 Pixel 里的？**
   不是硬编码。每次商家打开 Dashboard，loader 会调 `ensurePixelActivated(admin, APP_URL)`（见 `app/services/pixel.server.ts`），用 Shopify Admin GraphQL 的 `webPixelCreate` / `webPixelUpdate` mutation 把当前 app URL 写进 pixel 的 `settings.apiEndpoint`。
   这样你本地 dev 用 cloudflare tunnel 换 URL 也能自动同步。

---

### 2.2 通路 B：Shopify 服务器（Webhook） → `/webhooks/*`

**场景**：兜底数据源。即使买家屏蔽了 JS，订单一旦创建，Shopify 一定会 POST 给你。

**角色**：
- "前端"：Shopify 自家服务器（对你而言就是一个可信的外部系统）
- 后端：`app/routes/webhooks.orders.create.ts`、`webhooks.checkouts.create.ts`、`webhooks.carts.*.ts`、`webhooks.app.uninstalled.ts`

**注册位置**：`app/shopify.server.ts` 的 `webhooks: { ORDERS_CREATE: { deliveryMethod: "HTTP", callbackUrl: "/webhooks/orders/create" }, ... }`。app 安装时 SDK 自动调 Shopify API 注册这些订阅。

**流程**（以下单为例）：

```
Shopify 服务器                            本项目                         SQLite
──────────────                            ──────                         ──────

[买家付款成功]
     │
     ▼
POST https://<app>/webhooks/orders/create
  X-Shopify-Hmac-Sha256: <签名>
  X-Shopify-Topic: orders/create
  body: { id, total_price, currency, cart_token, line_items, ... }
                                          │
                                          ▼
                                action({ request }) in webhooks.orders.create.ts
                                          │
                                          │ const { topic, shop, payload } =
                                          │   await shopify.authenticate.webhook(request)
                                          │     ↑ SDK 内部校验 HMAC，不对就抛
                                          │
                                          │ if topic != ORDERS_CREATE → 400
                                          │
                                          │ ★ 关联 session：
                                          │   用 order.cart_token 去 BehaviorEvent 里查
                                          │   （前端 pixel 之前写过一条同 cart_token 的 add_to_cart）
                                          │   查不到就新建一个 visitorId="order_xxx" 的 session
                                          │
                                          │ prisma.behaviorEvent.create({ eventType: "purchase", ... }) ──► BehaviorEvent
                                          │ recordMetric({ eventType: "purchase", value, currency }) ─────► MetricHourly
                                          │                                                               └─► broadcaster.publish()
                                          ▼
                                 return 200 { success: true }
```

**关键点**：

1. **Webhook 必须快速返回 200**。Shopify 默认 5s 超时，失败会重试（退避到最多 48 小时）。所以写 webhook handler 时**能异步的都异步**，不要阻塞。目前代码是串行 await，量大了要改成队列。

2. **幂等性**：Shopify 可能重发同一个事件。本项目目前**没有做幂等**——重发会插入两条 `BehaviorEvent` 和两次 `+1` 的 metric。生产前应加 `@@unique([shop, eventType, orderId])` 或 idempotency key。

3. **Webhook vs Pixel 的重合**：`add_to_cart` 和 `purchase` 在两条通路里都会被记录（pixel 记一次，webhook 又记一次）。目前是**有意的双写**（pixel 可能丢，webhook 兜底），代价是 metric 可能翻倍。下一步可以按 `cartToken` / `orderId` 去重。

---

### 2.3 通路 C：商家 Dashboard → `loader` + SSE

这条通路是**最能体现"全栈"心智**的。它把"后端返回数据"和"前端渲染页面"糅在同一个文件里。

**角色**：
- 前端：`app/routes/app._index.tsx`（React 组件 `Dashboard`）
- 后端：**同一个文件**里的 `export async function loader`
- 实时通道：`app/routes/api.stream.ts`（SSE）+ `app/services/broadcaster.server.ts`（进程内 pub/sub）

#### 2.3.1 首次进入页面（SSR）

```
商家浏览器              Node 进程 (React Router)              Prisma / Shopify
──────────              ────────────────────────              ────────────────

GET /app?shop=xxx&host=xxx&embedded=1&hmac=...
  │
  ▼  (Shopify Admin iframe 把请求带着 session token 发过来)
                              │
                              ▼
                      handleRequest() in entry.server.tsx
                              │
                              ▼
                      匹配路由: app.tsx (父) → app._index.tsx (子)
                              │
                              ▼
                      ── 父 loader ──
                      app.tsx::loader(request)
                          await shopify.authenticate.admin(request)  ──►（可能触发 OAuth/token exchange）
                          return { apiKey }
                              │
                              ▼
                      ── 子 loader ──
                      app._index.tsx::loader(request)
                          await shopify.authenticate.admin(request)
                          prisma.metricHourly.findMany({ shop, hourBucket >= 24h })  ──► 拿回小时聚合
                          ensurePixelActivated(admin, APP_URL)  ──► GraphQL 同步 pixel settings
                          return { shop, rows, pixelStatus }
                              │
                              ▼
                      renderToPipeableStream(<ServerRouter .../>)
                          ↑ React 在服务端执行 App() / Dashboard() 组件
                          ↑ useLoaderData() 直接拿到 rows
                          ↑ 但 useEffect() 不执行（SSR 不跑 effect）
                              │
                              ▼
                      返回完整 HTML + 嵌入的 JSON 数据 + JS bundle 引用
  ◄──────────────────────────┘

[浏览器收到 HTML]
  │
  ▼
显示首屏（已经有图表数据，不是 loading）
  │
  ▼
下载 / 执行 JS bundle → React hydrate
  │
  ▼
Dashboard() 在浏览器里再跑一次
  │ useLoaderData() 从内嵌 JSON 读出 rows (不会再发请求)
  │ useEffect(() => { 建 EventSource, 起 10s revalidate timer }, [])
  │ useState(mounted=true) → 触发 Recharts 渲染（SSR 阶段故意跳过 Recharts）
  ▼
可交互 SPA
```

**几个关键全栈概念**：

1. **"loader 数据"是怎么从 Node 传到浏览器的**？
   React Router 把 loader 的返回值**序列化成 JSON**，塞进 HTML 里一个 `<script>` 标签。hydration 时 `useLoaderData()` 直接读这块内存，不再发 HTTP 请求。所以首屏**零额外 round-trip**。

2. **为什么要 `mounted` state 才渲染 Recharts**？
   见 `app._index.tsx` 注释：Recharts 的 `ResponsiveContainer` 需要测 DOM 尺寸，SSR 时没有 DOM，会报 `width(-1) height(-1)` 警告。解法：SSR 阶段不渲染图表（`mounted=false`），等 hydration 后 `useEffect` 把 `mounted` 置 true 再渲染。**这是 SSR 最典型的坑**：任何依赖浏览器 API 的组件都要"延后渲染"。

3. **`useEffect(() => {...}, [])` 里才可以用 `EventSource`**。直接在组件顶层 `new EventSource(...)` 会在 SSR 阶段炸掉（Node 没有 `EventSource`）。

#### 2.3.2 实时更新（SSE）

```
商家浏览器                                    Node 进程
──────────                                    ─────────

[hydration 完成后]
  │
  ▼
new EventSource("/api/stream")
  │
  ▼ GET /api/stream  (带 Shopify session cookie)
                                            │
                                            ▼
                                   loader in api.stream.ts
                                            │
                                            │ await shopify.authenticate.admin(request)
                                            │ subscribe(shop, cb)  ← broadcaster.server.ts
                                            │ 返回 ReadableStream (keep-alive)
                                            │
                                            │ 初始消息:  data: {"type":"hello",...}
                                            │ 每 20s:    : ping        ← 防中间代理断开
                                            ▼
  ◄── text/event-stream ────────────────────

[同时，任一条 /api/events 或 /webhooks/* 调 recordMetric()]
                                            │
                                            │ publish({ shop, eventType, value })
                                            │   ↓ emitter.emit(`shop:${shop}`, event)
                                            │   ↓ 触发上面 subscribe 的 cb
                                            │
                                            ▼
                                   controller.enqueue(`data: {"type":"metric",...}\n\n`)
                                            │
  ◄── SSE 推一帧 ──────────────────────────┘
es.onmessage:
  setLive(prev => [...prev, delta])
      ↑ 本地 buffer 叠加，立刻看到 +1

[每 10s]
  revalidator.revalidate()  ← 触发 React Router 重跑当前页 loader
    │
    ▼ GET /app/?_data=routes%2Fapp._index  (React Router 内部约定)
                                            │
                                            ▼
                                 再跑一次 app._index.tsx::loader
                                 返回最新 rows (JSON)
  ◄──────────────────────────────────────
useLoaderData() 新值 → 重渲染
setLive([]) 清空本地 buffer
```

**为什么要 "SSE + 每 10s revalidate" 双重机制**？

- SSE 给**瞬时反馈**（用户看到计数立刻 +1）。
- 10s revalidate 给**权威一致性**（SSE 可能漏消息、可能多 tab、可能进程内 pub/sub 丢失；DB 是唯一真相）。
- 这是后端同学很熟悉的模式："乐观 UI + 最终一致"。

**为什么 broadcaster 用 Node `EventEmitter` 而不是 Redis**？

见注释："单进程原型够用，水平扩展后换 Redis Pub/Sub"。现在起 2 个 node 实例，实例 A 收到的事件，实例 B 的 SSE 订阅者看不到。

---

## 3. 身份认证（OAuth / Session Token）一张图看懂

这一块 Shopify SDK 替你做了 99%，但理解它对理解 loader 的第一行 `await shopify.authenticate.admin(request)` 很重要。

```
[商家在 Shopify App Store 点安装]
   │
   ▼
Shopify → GET https://<app>/?shop=xxx&hmac=...
   │
   ▼  _index.tsx 发现无 embedded → redirect /auth?shop=xxx
   │
   ▼  auth._index.tsx → redirect /auth/login?shop=xxx
   │
   ▼  auth.login.tsx::loader → shopify.login(request)
   │      发现有 shop 参数 → throw redirect 到 Shopify OAuth 授权页
   │
   ▼  商家点"安装"
   │
   ▼  Shopify 回调 /auth/callback（SDK 内部处理）→ 存 Session 到 Prisma（Session 表）
   │
   ▼  redirect /auth/complete → redirect /app?shop=xxx
   │
   ▼  此后每次请求 /app：
       shopify.authenticate.admin(request)
         - 从 iframe 里的 App Bridge 拿 session token (JWT)
         - 校验 → 从 Prisma Session 表查 access token
         - 装配 admin GraphQL client 给你用
```

关键信息存在 `Session` 表（见 `schema.prisma`），`PrismaSessionStorage` 自动管理。access token 不在前端出现，前端只持有短期 JWT session token（由 App Bridge 每次发请求时在 `Authorization` header 里带上）。

---

## 4. 数据模型与写入路径

```
VisitorSession (会话) 1 ─── n BehaviorEvent (原始事件)
                                    │
                                    │ 每次写入同步触发
                                    ▼
                             MetricHourly (小时聚合)
                                    │
                                    │ publish()
                                    ▼
                             broadcaster EventEmitter
                                    │
                                    ▼
                             SSE /api/stream → 浏览器
```

### 4.1 谁在写 `BehaviorEvent`？

| 写入点 | 事件类型 | 来源 |
|---|---|---|
| `api.events.ts` action | page_view / product_view / add_to_cart / remove_from_cart / search / checkout_start / purchase / wishlist_add | Web Pixel |
| `webhooks.carts.update.ts` | add_to_cart | Shopify |
| `webhooks.checkouts.create.ts` | checkout_start | Shopify |
| `webhooks.orders.create.ts` | purchase | Shopify |

### 4.2 谁在读 `MetricHourly`？

只有 `app._index.tsx::loader` 读，用于渲染近 24h 的条形/折线图。Dashboard 组件本身不直接查 `BehaviorEvent`（表会大，走聚合表）。

### 4.3 为什么要有 `MetricHourly`？

典型的"读写分离"优化：

- 写侧：每次事件都 `upsert` 当前小时的一行（主键：`[shop, hourBucket, eventType, currency]`）。
- 读侧：Dashboard 只需要读 24 行（24 小时）× N 种事件类型，而不是扫全表几百万条 `BehaviorEvent`。

这是后端同学熟悉的预聚合思路（像每分钟维度的 Rollup 表），只是这里用了 Prisma 的 `upsert` + `increment` 做原子累加。

---

## 5. 运行时 & 开发模式

### 5.1 启动命令

```
npm run dev          → react-router dev (直接启本地 vite，无 Shopify tunnel)
npm run dev:shopify  → shopify app dev (启 cloudflare tunnel + 自动改 shopify.app.toml 的 URL + 给 Pixel 扩展做 dev)
```

`shopify app dev` 启动时会：
1. 开一条 cloudflare tunnel（`*.trycloudflare.com`），把公网请求转到本地的 Vite dev server。
2. 把 tunnel URL 以 `HOST` 环境变量注入你的进程 —— 这就是 `shopify.server.ts` 里 `APP_URL = SHOPIFY_APP_URL || HOST` 那一行的由来。
3. 自动把 `shopify.app.toml` 的 `application_url` 改成当前 tunnel URL（`[build] automatically_update_urls_on_dev = true`）。
4. 编译 pixel extension（见 `extensions/behavior-pixel/dist/`），并把它部署到你的 dev store。

### 5.2 请求分流

所有请求都先到 Vite dev server（dev）或 `react-router-serve`（prod），再由 React Router 的文件路由分发：

```
/                          → app/routes/_index.tsx
/app                       → app/routes/app.tsx (layout)
/app/                      → app/routes/app._index.tsx (Dashboard)
/auth, /auth/login, /auth/complete, /auth/*  → app/routes/auth*.tsx
/api/events                → app/routes/api.events.ts
/api/stream                → app/routes/api.stream.ts
/webhooks/app/uninstalled  → app/routes/webhooks.app.uninstalled.ts
/webhooks/orders/create    → app/routes/webhooks.orders.create.ts
/webhooks/carts/create     → app/routes/webhooks.carts.create.ts
/webhooks/carts/update     → app/routes/webhooks.carts.update.ts
/webhooks/checkouts/create → app/routes/webhooks.checkouts.create.ts
```

**命名约定**（flat routes）：
- `.` 表示 URL 的 `/`（`app.tsx` → `/app`，`api.events.ts` → `/api/events`）。
- `_index.tsx` 是父路由的"默认子路由"。
- `$` 表示路径参数（`auth.$.tsx` → `/auth/*` catch-all）。
- 括号 `[.ico]` 转义字面点号（`favicon[.ico].tsx` → `/favicon.ico`）。

---

## 6. 从后端视角看"组件函数"跟 controller 的差别

这是后端同学最容易混淆的地方。放一段实际代码对照：

```typescript
export async function loader({ request }: LoaderFunctionArgs) {
  // ① 只在 Node 上运行。等价于你熟悉的 Spring @GetMapping 方法体。
  const { session } = await shopify.authenticate.admin(request);
  const rows = await prisma.metricHourly.findMany({ where: { shop: session.shop } });
  return Response.json({ shop: session.shop, rows });
}

export default function Dashboard() {
  // ② 在 Node 上跑一次（用于 SSR 出 HTML），再在浏览器里跑一次（hydration 后每次 state/props 变又跑）。
  // 这里绝对不能 import Prisma，也不能直接 fs / 读环境密钥。
  const data = useLoaderData() as LoaderData;   // ← 两端都能拿到 loader 的返回值
  const [live, setLive] = useState<LiveDelta[]>([]);

  useEffect(() => {
    // ③ 只在浏览器运行（Node SSR 不跑 effect）。可以 new EventSource，可以读 window。
    const es = new EventSource("/api/stream");
    es.onmessage = (evt) => setLive(/* ... */);
    return () => es.close();
  }, []);

  return <div>{/* ... */}</div>;
}
```

记住三句话：

- `loader` / `action` → 只在 Node 跑。可以用 Prisma、读 env。
- 组件函数体 → Node 和浏览器**都会跑**。不要在顶层碰 `window`、Prisma、fs。
- `useEffect(() => {...})` → 只在浏览器跑。放副作用（订阅、定时器、DOM 操作）。

`.server.ts` 后缀是编译期保险：只要被 `*.server.ts` import 的依赖（比如 Prisma）都会被打包器自动剔除出浏览器 bundle。所以把 "只能在服务端用的东西" 都写在 `.server.ts` 里是硬性纪律。

---

## 7. 典型端到端案例：一次成功下单

跟踪一次完整的购买流，看数据是怎么流转的：

```
T+0s   买家访问店铺首页
       → Web Pixel:  page_viewed
       → POST /api/events { eventType: "page_view" }
       → BehaviorEvent 插 1 条，MetricHourly upsert
       → broadcaster.publish → 仪表盘实时 +1

T+30s  买家看商品详情
       → Web Pixel:  product_viewed
       → POST /api/events { eventType: "product_view", productId, value }
       → (同上)

T+60s  买家加购
       → Web Pixel:  product_added_to_cart
       → POST /api/events { eventType: "add_to_cart", cartToken }
       → (同上)
       ～ 几乎同时 ～
       Shopify 服务器发 CARTS_UPDATE webhook
       → POST /webhooks/carts/update
       → 又插一条 BehaviorEvent (eventType: add_to_cart)
       → MetricHourly 再 +1        ← ⚠️ 当前未去重，指标会翻倍

T+120s 买家点结账
       → Web Pixel:  checkout_started
       → POST /api/events { eventType: "checkout_start", value }
       ～ 几乎同时 ～
       Shopify 服务器发 CHECKOUTS_CREATE webhook
       → POST /webhooks/checkouts/create
       → 再插一条 (eventType: checkout_start)

T+180s 买家付款成功
       → Web Pixel:  checkout_completed   (如果页面没跳走)
       → POST /api/events { eventType: "purchase", orderId, value }
       ～ 几乎同时 ～
       Shopify 服务器发 ORDERS_CREATE webhook  (这个是兜底关键)
       → POST /webhooks/orders/create
       → 再插一条 (eventType: purchase)

同时，商家的 Dashboard:
  - SSE 实时 push 收到每个 metric，计数立即跳动
  - 每 10s 自动 revalidate loader，从 MetricHourly 拉权威值
  - 图表平滑更新
```

---

## 8. 给你的学习路径建议

按重要性/收益排序，建议**按这个顺序**读源码并自己改：

1. **读通路 A（`api.events.ts` + pixel）**：全栈最简单的"前端发请求、后端写库"循环。理解 CORS、text/plain 绕预检。
2. **读 `app._index.tsx` 里的 `loader` + 组件**：理解 SSR 数据流 `loader → HTML → hydrate → useLoaderData`。这是 React Router / Next.js 心智的核心。
3. **读 SSE 那一段（`api.stream.ts` + broadcaster + `useEffect` 里的 EventSource）**：理解"服务端 push 给浏览器"怎么做。
4. **读 `shopify.server.ts` + `auth.*.tsx` 链路**：理解 OAuth 怎么落进 loader 的第一行 `authenticate.admin()`。
5. **读 webhook 三连**：你熟悉的领域，主要看签名校验和幂等（或缺失）。
6. **最后再碰 `pixel.server.ts`**：这是 Shopify GraphQL Admin API 的实战样例，顺带理解"应用配置同步"这种运维型逻辑。

### 动手练习（每个都能做成一个 PR）

| 题目 | 练到的知识点 |
|---|---|
| 给 `BehaviorEvent` 加 `(shop, eventType, orderId)` 唯一索引，webhook 去重 | Prisma 迁移、幂等 |
| Dashboard 增加"最近事件列表"分页，接 `GET /api/events` | loader 里带 query、分页、前后端 JSON 契约 |
| 把 broadcaster 换成 Redis Pub/Sub，支持多进程 | 跨进程 pub/sub、docker-compose |
| 给 pixel 加事件批量发送（攒 5 条或 2s 一发） | 浏览器侧批处理、可靠性 |
| 加一个 `/api/events/export?shop=xxx&from=&to=` CSV 导出 | stream 响应、Content-Disposition |
| Dashboard 增加"按 referrer 聚合 top 10"卡片 | 引入第二张聚合表 + 维度建模 |

---

## 9. 附：关键源码索引

| 关注点 | 文件 |
|---|---|
| 入口（SSR 渲染管线） | `app/entry.server.tsx` |
| 根 layout | `app/root.tsx` |
| 路由注册方式 | `app/routes.ts`（flat routes） |
| 首页重定向规则 | `app/routes/_index.tsx` |
| 嵌入应用 layout（注入 App Bridge） | `app/routes/app.tsx` |
| **仪表盘（loader + 组件 + SSE 客户端）** | `app/routes/app._index.tsx` |
| OAuth 登录表单 | `app/routes/auth.login.tsx` |
| **事件采集 API** | `app/routes/api.events.ts` |
| **SSE 推送 API** | `app/routes/api.stream.ts` |
| Webhook 四件套 | `app/routes/webhooks.*.ts` |
| Shopify SDK 配置 + webhook 订阅清单 | `app/shopify.server.ts` |
| **小时聚合服务** | `app/services/metrics.server.ts` |
| 进程内 pub/sub | `app/services/broadcaster.server.ts` |
| Web Pixel 配置同步 | `app/services/pixel.server.ts` |
| CORS 工具 | `app/utils/cors.server.ts` |
| Prisma 数据模型 | `prisma/schema.prisma` |
| Web Pixel 前端采集脚本 | `extensions/behavior-pixel/src/index.js` |
| Web Pixel 扩展配置 | `extensions/behavior-pixel/shopify.extension.toml` |
| Vite 配置（dev CORS、tunnel 允许列表） | `vite.config.ts` |
| 应用配置（client_id、webhook api 版本） | `shopify.app.toml` |
