# AI Sales Chatbot

基于 OpenAI Agents SDK 的 AI 销售客服机器人，面向跨境电商（Shopify）场景，支持企业微信、微信、WhatsApp、Messenger 等多渠道接入。

## 核心能力

- 多意图路由：销售咨询、售后服务、转人工客服
- 商品检索、加购、结算、订单查询等销售工具
- 企业微信渠道人工接管（转人工、会话接管、回复同步）
- 事件分析、用户画像、知识库检索
- 网页演示前端（模拟顾客对话 + 商家接管面板）

## 快速开始

```bash
bash scripts/start_app.sh --dev --local
```

详见 `docs/` 目录下的设计文档与跑通测试文档。

> 注意：`agent.env`、`gateway.env` 等配置中的密钥已脱敏为 `changeme`，运行前需填入真实值。
