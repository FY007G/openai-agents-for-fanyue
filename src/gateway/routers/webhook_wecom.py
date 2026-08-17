"""WeCom (企业微信自建应用) webhook — merchant takeover (inbound) direction.

Merchant replies in the 企业微信 app conversation arrive here. The observed
wire format is an AES-encrypted XML envelope:

    POST /webhook/wecom?msg_signature=...&timestamp=...&nonce=...
    body: <xml><ToUserName>corpid</ToUserName>
              <Encrypt><![CDATA[<base64 AES payload>]]></Encrypt></xml>

The documented JSON envelope ({"msg_signature","timestamp","nonce","encrypt"})
is also accepted for forward compatibility. GET performs WeCom's callback URL
verification (decrypt echostr). Not JWT-protected — WeCom cannot present a
Shopify token. We always answer "success" so WeCom stops retrying even when a
message is intentionally ignored.
"""
import logging
import os
import json

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.channels import get_adapter
from src.gateway.channels.wecom import decrypt_message, xml_to_dict
from src.gateway.database import get_db
from src.gateway.services import bridge_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook", tags=["wecom"])


def _config() -> dict:
    """Read callback config lazily so tests/dev can set env at runtime."""
    return {
        "token": os.getenv("WECOM_TOKEN", ""),
        "aes_key": os.getenv("WECOM_ENCODING_AES_KEY", ""),
        "corpid": os.getenv("WECOM_CORP_ID", ""),
    }


@router.get("/wecom")
async def verify_webhook(request: Request) -> Response:
    """WeCom callback verification: decrypt echostr and echo it back."""
    params = dict(request.query_params)
    cfg = _config()
    echostr = params.get("echostr", "")
    if not cfg["token"] or not cfg["aes_key"]:
        # Dev mode: no config — echo raw so manual callback testing works.
        logger.warning(
            "[WeCom] callback token/aes key not set — echoing raw echostr (dev)"
        )
        return Response(content=echostr, media_type="text/plain")
    try:
        plain = decrypt_message(
            cfg["aes_key"], cfg["token"], cfg["corpid"],
            params.get("msg_signature", ""),
            params.get("timestamp", ""),
            params.get("nonce", ""),
            echostr,
        )
        return Response(content=plain, media_type="text/plain")
    except Exception:
        logger.exception("[WeCom] callback verification failed")
        return Response(content="Verification failed", status_code=403)


@router.post("/wecom")
async def receive_message(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    """Merchant takeover inbound: decrypt, parse, inject into the web session."""
    raw = await request.body()
    params = dict(request.query_params)
    msg_signature = params.get("msg_signature", "")
    timestamp = params.get("timestamp", "")
    nonce = params.get("nonce", "")
    encrypt = ""

    # 1) JSON envelope (documented format).
    try:
        data = json.loads(raw or b"{}")
    except Exception:
        data = {}
    if data:
        msg_signature = data.get("msg_signature") or msg_signature
        timestamp = data.get("timestamp") or timestamp
        nonce = data.get("nonce") or nonce
        encrypt = data.get("encrypt") or ""

    # 2) XML envelope (observed wire format: <xml><Encrypt>...</Encrypt></xml>).
    if not encrypt:
        try:
            msg_dict = xml_to_dict(raw or b"")
            encrypt = msg_dict.get("Encrypt", "")
        except Exception:
            logger.warning(
                "[WeCom] callback body not JSON/XML: content_type=%s body=%r",
                request.headers.get("content-type"),
                (raw or b"")[:300],
            )

    if not encrypt:
        logger.warning("[WeCom] callback has no encrypt payload — ignored")
        return Response(content="success", media_type="text/plain")

    cfg = _config()
    if not cfg["token"] or not cfg["aes_key"] or not cfg["corpid"]:
        logger.warning("[WeCom] callback config incomplete — message ignored")
        return Response(content="success", media_type="text/plain")

    try:
        xml_text = decrypt_message(
            cfg["aes_key"], cfg["token"], cfg["corpid"],
            msg_signature, timestamp, nonce, encrypt,
        )
    except Exception:
        logger.warning("[WeCom] Bad callback signature/decrypt — ignored")
        return Response(content="success", media_type="text/plain")

    adapter = get_adapter("wecom")
    if adapter is None:
        return Response(content="success", media_type="text/plain")

    inbound = adapter.parse_xml(xml_text.encode("utf-8"))
    if inbound is None:
        # events / non-text messages — nothing to do
        return Response(content="success", media_type="text/plain")

    logger.info(
        "[WeCom] Inbound merchant reply from=%s: %s",
        inbound.recipient_id, inbound.text[:100],
    )
    try:
        result = await bridge_service.handle_merchant_reply(
            db,
            channel="wecom",
            recipient_id=inbound.recipient_id,
            text=inbound.text,
            message_id=inbound.message_id,
        )
        if result is None:
            logger.info(
                "[WeCom] Inbound from=%s ignored (no active bridge)",
                inbound.recipient_id,
            )
    except Exception:
        logger.exception(
            "[WeCom] Error injecting merchant reply from=%s",
            inbound.recipient_id,
        )
    return Response(content="success", media_type="text/plain")
