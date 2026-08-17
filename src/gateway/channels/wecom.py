"""Merchant-side WeCom (企业微信自建应用) adapter.

Outbound:  POST /cgi-bin/message/send — pushes mirrored web-chat messages into
           the merchant's 企业微信 app conversation in real time (no 48h
           customer-service window; rate-limited to 30 msg/min per member).
Inbound:   WeCom pushes the merchant's reply to the configured callback URL as
           an AES-encrypted XML envelope — observed wire format is
           ``<xml><Encrypt>...</Encrypt></xml>`` with msg_signature/timestamp/
           nonce as URL query params (a JSON envelope is also accepted). This
           adapter decrypts it and parses the plain text message.

Credentials:
    WECOM_CORP_ID        企业微信 CorpID
    WECOM_AGENT_ID       自建应用 AgentId
    WECOM_APP_SECRET     自建应用 Secret
    WECOM_TOKEN          回调 Token（与后台配置一致）
    WECOM_ENCODING_AES_KEY  回调 EncodingAESKey（与后台配置一致）
"""
import base64
import hashlib
import logging
import os
import struct
import time
import xml.etree.ElementTree as ET

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from src.gateway.channels.base import ChannelAdapter, InboundMessage

logger = logging.getLogger(__name__)

API_BASE = "https://qyapi.weixin.qq.com"

# access_token is valid ~2h; refresh 5 minutes early. Module-level cache is
# fine for a single gateway instance; multi-instance deployments should move
# this to Redis (WeCom invalidates tokens when refreshed from another host).
_token_cache: dict = {"token": None, "expires_at": 0.0}


def _sha1_signature(token: str, timestamp: str, nonce: str, encrypt: str) -> str:
    parts = sorted([token, timestamp, nonce, encrypt])
    return hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()


def check_signature(
    token: str, timestamp: str, nonce: str, encrypt: str, signature: str
) -> bool:
    """WeCom callback signature: SHA1(sort([token, timestamp, nonce, encrypt]))."""
    if not token or not timestamp or not nonce or not encrypt or not signature:
        return False
    return _sha1_signature(token, timestamp, nonce, encrypt) == signature


def _aes_key(encoding_aes_key: str) -> bytes:
    """EncodingAESKey (43 chars) → 32-byte AES-256 key."""
    if len(encoding_aes_key) != 43:
        raise ValueError("WECOM_ENCODING_AES_KEY must be 43 characters")
    return base64.b64decode(encoding_aes_key + "=")


def _decrypt_xml(encoding_aes_key: str, encrypt: str, corpid: str) -> str:
    """Decrypt a WeCom callback payload and return the inner XML text.

    Plaintext layout (before PKCS#7 removal): random(16) + msg_len(4, big
    endian) + XML + receiveid(corpid). The trailing corpid is validated to
    reject payloads not addressed to our enterprise.
    """
    key = _aes_key(encoding_aes_key)
    iv = key[:16]
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    raw = decryptor.update(base64.b64decode(encrypt)) + decryptor.finalize()

    pad = raw[-1]
    if pad < 1 or pad > 32:
        raise ValueError("invalid PKCS#7 padding")
    raw = raw[:-pad]
    if len(raw) < 20:
        raise ValueError("plaintext too short")

    msg_len = struct.unpack(">I", raw[16:20])[0]
    msg = raw[20:20 + msg_len]
    receive_id = raw[20 + msg_len:].decode("utf-8", errors="ignore")
    if corpid and receive_id != corpid:
        raise ValueError(f"receiveid mismatch: got {receive_id!r}")
    return msg.decode("utf-8")


def decrypt_message(
    encoding_aes_key: str,
    token: str,
    corpid: str,
    msg_signature: str,
    timestamp: str,
    nonce: str,
    encrypt: str,
) -> str:
    """Verify the WeCom callback signature and decrypt ``encrypt`` to XML."""
    if not check_signature(token, timestamp, nonce, encrypt, msg_signature):
        raise ValueError("callback signature mismatch")
    return _decrypt_xml(encoding_aes_key, encrypt, corpid)


def xml_to_dict(raw: bytes) -> dict:
    root = ET.fromstring(raw.decode("utf-8"))
    return {child.tag: child.text or "" for child in root}


class WeComChannelAdapter(ChannelAdapter):
    channel = "wecom"

    async def _get_access_token(self) -> str | None:
        now = time.time()
        cached = _token_cache["token"]
        if cached and _token_cache["expires_at"] > now + 300:
            return cached

        corpid = os.getenv("WECOM_CORP_ID", "")
        secret = os.getenv("WECOM_APP_SECRET", "")
        if not corpid or not secret:
            logger.warning("[WeCom] WECOM_CORP_ID/WECOM_APP_SECRET not set — mirror skipped")
            return None

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(
                    f"{API_BASE}/cgi-bin/gettoken",
                    params={"corpid": corpid, "corpsecret": secret},
                )
                data = resp.json()
        except Exception:
            logger.exception("[WeCom] access_token request failed")
            return None

        if "access_token" not in data:
            logger.error("[WeCom] access_token error: %s", str(data)[:300])
            return None
        _token_cache["token"] = data["access_token"]
        _token_cache["expires_at"] = now + int(data.get("expires_in", 7200))
        return _token_cache["token"]

    async def send_text(self, recipient_id: str, text: str) -> bool:
        """Push a plain-text message to the merchant's 企业微信 app chat."""
        agent_id = os.getenv("WECOM_AGENT_ID", "")
        token = await self._get_access_token()
        if not agent_id or not token:
            logger.warning("[WeCom] WECOM_AGENT_ID/access_token missing — mirror skipped")
            return False

        url = f"{API_BASE}/cgi-bin/message/send"
        payload = {
            "touser": recipient_id,
            "msgtype": "text",
            "agentid": int(agent_id),
            "text": {"content": text},
            "safe": 0,
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    url, params={"access_token": token}, json=payload
                )
                data = resp.json()
        except Exception:
            logger.exception("[WeCom] send_text transport error to=%s", recipient_id)
            return False

        errcode = data.get("errcode", -1)
        if errcode != 0:
            logger.error(
                "[WeCom] message/send failed (errcode=%s) to=%s: %s",
                errcode, recipient_id, str(data)[:300],
            )
            return False
        return True

    def parse_webhook(self, payload: dict) -> InboundMessage | None:
        # WeCom pushes an encrypted JSON envelope, not plain JSON — the router
        # decrypts first and then calls parse_xml().
        return None

    def parse_xml(self, raw: bytes) -> InboundMessage | None:
        try:
            msg = xml_to_dict(raw)
        except Exception:
            logger.exception("[WeCom] Failed to parse XML body")
            return None

        if msg.get("MsgType") != "text":
            return None  # events / image / voice ... — not a merchant text reply

        text = (msg.get("Content") or "").strip()
        userid = (msg.get("FromUserName") or "").strip()
        msg_id = (msg.get("MsgId") or "").strip()
        if not text or not userid:
            return None
        return InboundMessage(
            channel=self.channel,
            recipient_id=userid,
            text=text,
            message_id=msg_id,
        )
