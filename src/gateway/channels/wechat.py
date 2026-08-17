"""Merchant-side WeChat adapter (公众号 / WeChat Official Account).

Outbound: 客服消息 (customer service message) API — pushes mirrored web-chat
          messages to the merchant's WeChat conversation with the account.
          Requires the merchant to have messaged the account within the last
          48h (standard WeChat limitation; takeover scenarios always qualify).
Inbound:  parse the XML message pushed by WeChat's server-config webhook.

Credentials: WECHAT_APP_ID / WECHAT_APP_SECRET (客服消息), WECHAT_TOKEN (签名).
"""
import hashlib
import logging
import os
import time
import xml.etree.ElementTree as ET

import httpx

from src.gateway.channels.base import ChannelAdapter, InboundMessage

logger = logging.getLogger(__name__)

API_BASE = "https://api.weixin.qq.com"

# access_token is valid ~2h; refresh 5 minutes early
_token_cache: dict = {"token": None, "expires_at": 0.0}

# ── 客服消息降级（48001 未授权 / 45015 48h窗口过期）──────────────────────
# 未认证的个人订阅号调用 custom/send 可能返回 48001。降级策略：镜像消息
# 先入队，等商家下次给公众号发消息时，通过「被动回复」（基础接口，所有
# 账号可用）把队列里的网页消息推给他。WECHAT_FORCE_FALLBACK=1 可强制走
# 降级（未认证账号直接启用，避免每次都打一次 API 拿 48001）。
_FALLBACK_ACTIVE = os.getenv("WECHAT_FORCE_FALLBACK", "").lower() in ("1", "true", "yes")
_FALLBACK_QUEUE: dict[str, list[str]] = {}  # openid -> pending texts
_FALLBACK_MAX_PER_RECIPIENT = 50


def _enqueue_fallback(recipient_id: str, text: str) -> None:
    items = _FALLBACK_QUEUE.setdefault(recipient_id, [])
    if len(items) >= _FALLBACK_MAX_PER_RECIPIENT:
        items.pop(0)  # keep the queue bounded, drop the oldest
    items.append(text)


def drain_fallback(recipient_id: str) -> list[str]:
    """Return and clear the pending mirrored texts for a recipient."""
    return _FALLBACK_QUEUE.pop(recipient_id, [])


def fallback_active() -> bool:
    return _FALLBACK_ACTIVE


def _cdata(s: str) -> str:
    """Escape `]]>` so it cannot break out of a CDATA section."""
    return s.replace("]]>", "]]]]><![CDATA[>")


def check_signature(token: str, signature: str, timestamp: str, nonce: str) -> bool:
    """WeChat server-config verification: SHA1(sort(token, timestamp, nonce))."""
    if not signature or not timestamp or not nonce:
        return False
    parts = sorted([token, timestamp, nonce])
    digest = hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()
    return digest == signature


def xml_to_dict(raw: bytes) -> dict:
    root = ET.fromstring(raw.decode("utf-8"))
    return {child.tag: child.text or "" for child in root}


class WeChatChannelAdapter(ChannelAdapter):
    channel = "wechat"

    async def _get_access_token(self) -> str | None:
        now = time.time()
        cached = _token_cache["token"]
        if cached and _token_cache["expires_at"] > now + 300:
            return cached

        appid = os.getenv("WECHAT_APP_ID", "")
        secret = os.getenv("WECHAT_APP_SECRET", "")
        if not appid or not secret:
            logger.warning("[WeChat] WECHAT_APP_ID/WECHAT_APP_SECRET not set — mirror skipped")
            return None

        url = f"{API_BASE}/cgi-bin/token"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(
                    url,
                    params={"grant_type": "client_credential", "appid": appid, "secret": secret},
                )
                data = resp.json()
        except Exception:
            logger.exception("[WeChat] access_token request failed")
            return None

        if "access_token" not in data:
            logger.error("[WeChat] access_token error: %s", str(data)[:300])
            return None
        _token_cache["token"] = data["access_token"]
        _token_cache["expires_at"] = now + int(data.get("expires_in", 7200))
        return _token_cache["token"]

    async def send_text(self, recipient_id: str, text: str) -> bool:
        global _FALLBACK_ACTIVE

        if _FALLBACK_ACTIVE:
            # 已确认客服消息不可用：入队，等商家下次发消息时被动回复
            _enqueue_fallback(recipient_id, text)
            logger.info(
                "[WeChat] Fallback mode active — text queued for passive reply to=%s",
                recipient_id,
            )
            return True

        token = await self._get_access_token()
        if not token:
            return False

        url = f"{API_BASE}/cgi-bin/message/custom/send"
        payload = {"touser": recipient_id, "msgtype": "text", "text": {"content": text}}
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(url, params={"access_token": token}, json=payload)
                data = resp.json()
        except Exception:
            logger.exception("[WeChat] custom/send transport error to=%s", recipient_id)
            return False

        errcode = data.get("errcode", 0)
        if errcode in (48001, 45015):
            # 48001: api not authorized（未认证账号）/ 45015: 48h 互动窗口过期
            _FALLBACK_ACTIVE = True
            _enqueue_fallback(recipient_id, text)
            logger.warning(
                "[WeChat] custom/send errcode=%s — switching to passive-reply fallback for to=%s",
                errcode, recipient_id,
            )
            return True
        if errcode != 0:
            logger.error(
                "[WeChat] custom/send failed (errcode=%s) to=%s: %s",
                errcode, recipient_id, str(data)[:300],
            )
            return False
        return True

    def parse_webhook(self, payload: dict) -> InboundMessage | None:
        # WeChat pushes XML, not JSON — use parse_xml() instead.
        return None

    def parse_xml(self, raw: bytes) -> InboundMessage | None:
        try:
            msg = xml_to_dict(raw)
        except Exception:
            logger.exception("[WeChat] Failed to parse XML body")
            return None

        if msg.get("MsgType") != "text":
            return None  # events / voice / image ... — not a merchant text reply

        text = (msg.get("Content") or "").strip()
        openid = (msg.get("FromUserName") or "").strip()
        msg_id = (msg.get("MsgId") or "").strip()
        if not text or not openid:
            return None
        return InboundMessage(
            channel=self.channel,
            recipient_id=openid,
            text=text,
            message_id=msg_id,
        )

    def build_passive_reply(self, raw: bytes, content: str) -> str:
        """Build a passive-reply XML for the merchant's incoming message.

        Passive reply is the base-level reply mechanism (all account types,
        no API auth needed) — used as the 48001/45015 fallback to deliver
        queued mirrored messages. Must be returned within 5 seconds.
        """
        try:
            msg = xml_to_dict(raw)
        except Exception:
            logger.exception("[WeChat] Failed to parse XML for passive reply")
            return ""
        to_user = msg.get("FromUserName", "")  # merchant's openid
        from_user = msg.get("ToUserName", "")  # account's original ID
        if not to_user or not from_user:
            return ""
        timestamp = int(time.time())
        return (
            "<xml>"
            f"<ToUserName><![CDATA[{_cdata(to_user)}]]></ToUserName>"
            f"<FromUserName><![CDATA[{_cdata(from_user)}]]></FromUserName>"
            f"<CreateTime>{timestamp}</CreateTime>"
            "<MsgType><![CDATA[text]]></MsgType>"
            f"<Content><![CDATA[{_cdata(content)}]]></Content>"
            "</xml>"
        )
