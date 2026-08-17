"""WeChat Official Account webhook — merchant takeover (inbound) direction.

WeChat pushes the merchant's messages to the configured server URL:
  POST /webhook/wechat (XML body + signature query params) → parse the
  merchant's text → reverse-lookup the bridged web session → inject the
  reply into the web chat history.
GET performs WeChat's server-config verification (echo echostr).

Not JWT-protected — WeChat cannot present a Shopify token. We always reply
"success" so WeChat stops retrying even when we intentionally ignore a
message (non-text, no active bridge, malformed, ...).
"""
import logging
import os

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.channels import get_adapter
from src.gateway.channels.wechat import check_signature, drain_fallback, xml_to_dict
from src.gateway.database import get_db
from src.gateway.services import bridge_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook", tags=["wechat"])

WECHAT_TOKEN = os.getenv("WECHAT_TOKEN", "")


def _signature_ok(request: Request) -> bool:
    """Skip signature checks while WECHAT_TOKEN is unset (dev phase)."""
    if not WECHAT_TOKEN:
        return True
    params = dict(request.query_params)
    return check_signature(
        WECHAT_TOKEN,
        params.get("signature", ""),
        params.get("timestamp", ""),
        params.get("nonce", ""),
    )


@router.get("/wechat")
async def verify_webhook(request: Request) -> Response:
    """WeChat server-config verification: echo echostr when signature matches."""
    params = dict(request.query_params)
    if _signature_ok(request):
        return Response(content=params.get("echostr", ""), media_type="text/plain")
    logger.warning("[WeChat] Server config verification failed: %s", params)
    return Response(content="Verification failed", status_code=403)


@router.post("/wechat")
async def receive_message(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    """Merchant takeover inbound: inject the merchant's WeChat reply into the
    bridged web session, and (fallback mode) deliver any queued mirrored web
    messages via a passive reply."""
    if not _signature_ok(request):
        logger.warning("[WeChat] Bad signature on POST")
        return Response(content="success", media_type="text/plain")

    adapter = get_adapter("wechat")
    if adapter is None:
        return Response(content="success", media_type="text/plain")

    raw = await request.body()
    try:
        msg_dict = xml_to_dict(raw)
    except Exception:
        logger.exception("[WeChat] Failed to parse XML body")
        return Response(content="success", media_type="text/plain")
    openid = msg_dict.get("FromUserName", "")

    # 1) inject the merchant's text reply into the bridged web session
    inbound = adapter.parse_xml(raw)
    if inbound is not None:
        logger.info("[WeChat] Inbound merchant reply from=%s: %s", inbound.recipient_id, inbound.text[:100])
        try:
            result = await bridge_service.handle_merchant_reply(
                db,
                channel="wechat",
                recipient_id=inbound.recipient_id,
                text=inbound.text,
                message_id=inbound.message_id,
            )
            if result is None:
                logger.info("[WeChat] Inbound from=%s ignored (no active bridge)", inbound.recipient_id)
        except Exception:
            logger.exception("[WeChat] Error injecting merchant reply from=%s", inbound.recipient_id)

    # 2) fallback delivery: drain queued mirrored web messages via passive reply
    #    (fires on ANY inbound message from the merchant, text or not)
    pending = drain_fallback(openid)
    if pending:
        content = "\n---\n".join(pending)
        reply = adapter.build_passive_reply(raw, content)
        if reply:
            logger.info("[WeChat] Passive-reply fallback to=%s delivered %d queued message(s)", openid, len(pending))
            return Response(content=reply, media_type="application/xml")

    return Response(content="success", media_type="text/plain")
