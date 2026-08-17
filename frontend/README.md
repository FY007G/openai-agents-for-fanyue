# Customer Behavior Tracker - Shopify App

一个轻量级的 Shopify 应用，用于采集和监听消费者在店铺的行为数据。

## 功能特性

### 追踪的事件类型

| 事件类型 | 采集方式 | 说明 |
|---------|---------|------|
| 页面浏览 | 前端 JS | 用户进入店铺首页或其他页面 |
| 商品浏览 | 前端 JS | 用户浏览商品详情页 |
| 加入购物车 | 前端 JS + Webhook | 用户添加商品到购物车 |
| 移除购物车 | 前端 JS | 用户从购物车移除商品 |
| 搜索行为 | 前端 JS | 用户搜索商品关键词 |
| 开始结账 | Webhook | 用户开始结账流程 |
| 完成购买 | Webhook | 用户完成订单支付 |
| 收藏商品 | 前端 JS | 用户收藏/心愿单商品 |

### Admin 仪表盘功能

- 数据概览（总事件数、访客数、总收入、订单数）
- 事件分布统计
- 转化漏斗分析
- 热门商品排行
- 最近事件列表

## 技术栈

- **框架**: React Router + Shopify App SDK
- **数据库**: SQLite + Prisma ORM
- **前端**: React + TailwindCSS
- **UI 组件**: Shopify Polaris

## 项目结构

```
customer-behavior-tracker/
├── app/                          # 主应用
│   ├── routes/                   # 路由
│   │   ├── api.events.ts         # 事件接收 API
│   │   ├── api.stats.ts          # 统计数据 API
│   │   ├── app._index.tsx        # Admin 仪表盘
│   │   └── webhooks/             # Webhook 处理
│   ├── shopify.server.ts         # Shopify SDK 配置
│   └── db.server.ts              # Prisma 客户端
├── extensions/
│   └── behavior-tracker/         # Theme App Extension
│       ├── assets/behavior-tracker.js  # 前端采集脚本
│       ├── blocks/tracker.liquid       # 主题块
│       └── snippets/behavior-tracker.liquid
└── prisma/
    └── schema.prisma             # 数据模型
```

## 快速开始

### 1. 安装依赖

```bash
cd customer-behavior-tracker
npm install
```

### 2. 配置环境变量

复制 `.env` 文件并填写必要信息：

```bash
SHOPIFY_API_KEY=your_api_key
SHOPIFY_API_SECRET=your_api_secret
SCOPES=write_themes,read_themes,read_orders,read_products
SHOPIFY_APP_URL=your_app_url
SESSION_SECRET=your_session_secret
DATABASE_URL="file:dev.sqlite"
```

### 3. 初始化数据库

```bash
npx prisma generate
npx prisma migrate dev --name init
```

### 4. 启动开发服务器

```bash
npm run dev
```

### 5. 安装应用到商店

使用 Shopify CLI 进行应用安装和部署：

```bash
npm run deploy
```

## 数据模型

### VisitorSession (访客会话)

```prisma
model VisitorSession {
  id          String   @id
  shop        String
  visitorId   String   // 唯一访客标识
  userAgent   String?
  referrer    String?
  landingPage String?
  createdAt   DateTime
  lastActiveAt DateTime
}
```

### BehaviorEvent (行为事件)

```prisma
model BehaviorEvent {
  id           String   @id
  shop         String
  sessionId    String
  eventType    String
  productId    String?
  productTitle String?
  variantId    String?
  query        String?
  cartToken    String?
  orderId      String?
  value        Float?
  currency     String?
  pageUrl      String?
  metadata     String?
  createdAt    DateTime
}
```

## API 接口

### POST /api/events

接收前端发送的行为事件。

**请求体:**
```json
{
  "shop": "my-shop.myshopify.com",
  "visitorId": "v_xxx",
  "eventType": "product_view",
  "productId": "12345",
  "productTitle": "Product Name"
}
```

### GET /api/events

获取事件列表（Admin 使用）。

**参数:**
- `shop`: 店铺域名（必需）
- `eventType`: 事件类型过滤
- `limit`: 返回数量
- `offset`: 偏移量

### GET /api/stats

获取统计数据。

**参数:**
- `shop`: 店铺域名（必需）
- `period`: 时间范围 (1d, 7d, 30d, all)

## Webhooks

应用注册了以下 Webhooks：

- `app/uninstalled` - 应用卸载
- `orders/create` - 订单创建
- `carts/create` - 购物车创建
- `carts/update` - 购物车更新
- `checkouts/create` - 结账开始

## 开发

```bash
# 运行开发服务器
npm run dev

# 类型检查
npm run typecheck

# 构建
npm run build
```

## License

UNLICENSED
