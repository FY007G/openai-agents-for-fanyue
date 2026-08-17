# 企业微信自建应用渠道 — 跑通测试方案（未执行）

> 状态：已执行完成（2026-08-12）。
> 目标：验证 channel="wecom" 双向链路——网页会话实时镜像到商家企业微信，商家回复实时注入网页会话。

## 0. 前置条件

- Docker 容器运行：ai-mysql(3307)、ai-es(9200)、ai-redis(6379)；未启动则 `docker start ai-mysql ai-es ai-redis`
- `local_secrets.env` 已写入 WeCom 配置（见第 1 节）
- 数据库迁移到最新：`ENV_FILE=gateway.env.local alembic -c alembic.ini upgrade head`
- 本地基线测试：`python3 -m pytest tests/gateway/test_wecom.py tests/gateway/test_bridge.py -q`
- 启动服务：
  - Agent(9876)：`./scripts/start_app.sh --dev --local`
  - Gateway(8001)：`ENV_FILE=gateway.env.local uvicorn src.gateway.app:app --port 8001`

## 1. 配置核对

`local_secrets.env` 应包含：

```text
WECOM_CORP_ID=ww97c8b47c7dcce2ef
WECOM_AGENT_ID=1000002
WECOM_APP_SECRET=OMO8kbBwU8PZH2ShNAu5-0u1-O9SH8ZxEd8VNlpBmPU
WECOM_TOKEN=5InKpe4tqxKUpGzs
WECOM_ENCODING_AES_KEY=lU1OKeCW20mVjqMyTpJknhNPi3Ztb4dI9vrDXSof5xF
```

## 2. 阶段 A：出站（网页 → 企业微信）

1. 验证 access_token：
   `curl -s "https://qyapi.weixin.qq.com/cgi-bin/gettoken?corpid=ww97c8b47c7dcce2ef&corpsecret=OMO8kbBwU8PZH2ShNAu5-0u1-O9SH8ZxEd8VNlpBmPU"`
   预期 `{"errcode":0,"access_token":"...","expires_in":7200}`；`40013/40001` 则先核对凭据。

2. 获取测试商家 userid：
   `curl -s "https://qyapi.weixin.qq.com/cgi-bin/user/list?access_token=$TOKEN&department_id=1&fetch_child=1"`
   从 `userlist` 取你的 `userid`，记为 `<USERID>`。

3. 触发接管：
   `curl -s -X POST http://localhost:8001/api/bridge/takeover/start -H "Content-Type: application/json" -d '{"shop_name":"fanyue-test","session_id":"wecom-e2e-1","channel":"wecom","channel_recipient_id":"<USERID>","ai_paused":true,"summary":"跑通测试"}'`
   预期：接口返回 `status=active`；企业微信应用会话收到“已接管会话 wecom-e2e-1。跑通测试”。

4. 网页用户发消息：
   `curl -s -N -X POST http://localhost:8001/api/chat -H "Content-Type: application/json" -d '{"message":"你好，我想退货","session_id":"wecom-e2e-1","shop_name":"fanyue-test","customer_id":"c9001","language":"zh"}'`
   预期：响应流直接 `done`（AI 跳过），企业微信实时收到 `用户: 你好，我想退货`。

## 3. 阶段 B：入站（企业微信 → 网页）

1. 配置回调：管理后台 → 自建应用 → 接收消息 → 设置API接收
   - URL：`https://<公网域名>/webhook/wecom`
   - Token：`5InKpe4tqxKUpGzs`
   - EncodingAESKey：`lU1OKeCW20mVjqMyTpJknhNPi3Ztb4dI9vrDXSof5xF`
   - 消息类型勾选「文本消息」；保存时企业微信 GET 验证，网关日志应解密成功。
   - 公网域名：优先 `bash scripts/_tunnel.sh start`（trycloudflare）；若后台拒绝，需真实域名 HTTPS 反代 8001。
   - **实际回调格式（实测）**：POST 的 URL 查询参数带 `msg_signature/timestamp/nonce`，body 是 XML
     `<xml><ToUserName>corpid</ToUserName><Encrypt>...</Encrypt></xml>`，`Encrypt` 为 AES 加密内容；
     网关已同时兼容 JSON 信封格式。

2. 商家在企业微信回复一条文本（如“好的，我这边帮您处理退货。”）
   预期：网关日志 `[WeCom] Inbound merchant reply from=<USERID>` → `[Bridge] Merchant reply injected`。

3. 验证注入：
   `curl -s "http://localhost:8001/api/chat/history?session_id=wecom-e2e-1&shop_name=fanyue-test"`
   预期 messages 中出现 `role=assistant, agent_name=human` 的商家回复。

## 4. 阶段 C：全链路闭环（推荐）

1. 商家先回复（完成绑定，AI 暂停）
2. 网页用户再发一条 → 企业微信实时收到镜像
3. 商家再回复一条 → 网页历史实时出现
4. 结束接管：`POST /api/bridge/takeover/end {"shop_name":"fanyue-test","session_id":"wecom-e2e-1"}`
5. 网页用户再发一条 → AI 恢复应答，不再镜像

## 5. 判定标准

- 阶段 A 通过 = 出站通（商家实时收到镜像）
- 阶段 B 通过 = 入站通（网页历史出现 agent_name=human 回复）
- 阶段 C 通过 = 全链路通（接管期间双向实时，结束后 AI 恢复）

## 5.1 实测结果（2026-08-12）

- 出站：商家收到“已接管会话 wecom-e2e-2。跑通测试”（中文正常）与镜像“用户: 你好，我想退货”，message/send 返回 0；
- 入站：商家回复经 XML 回调解密后注入 chat_messages（role=assistant, agent_name=human），日志出现 `[Bridge] Merchant reply injected`；
- 结束后 AI 恢复：takeover/end 后网页消息重新走 Agent（SSE 出现 text/message/done），不再镜像。

注意：演示店铺 `fanyue-test` 未在店铺注册表登记，best_seller 等工具会提示
`Shop 'fanyue-test' not found in registry`，AI 会优雅兜底应答；如需完整商品检索，请先注册店铺。

## 6. 常见问题

| 现象 | 可能原因 | 处理 |
|---|---|---|
| message/send 返回 60011/60012 | 应用可见范围未包含测试成员 | 管理后台把成员加入应用可见范围 |
| 回调保存报域名校验失败 | 随机隧道域名不被接受 | 换真实域名 HTTPS 反代 |
| GET 验证 403 | Token/EncodingAESKey 与本地不一致 | 逐字符核对 local_secrets.env |
| 收不到镜像但 errcode=0 | 商家未打开该应用会话/未加入企业 | 确认成员与可见范围 |
| 入站被忽略（no active bridge） | userid 与接管时不一致 | 用同一 userid 重新接管 |

## 7. 回滚

- 结束接管即可停止镜像；测试数据限于 fanyue-test / wecom-e2e-1 会话
- 如需停用渠道，注释掉 local_secrets.env 中 WECOM_*，公众号通道不受影响
