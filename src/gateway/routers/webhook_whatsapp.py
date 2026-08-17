"""WhatsApp Cloud API webhook — merchant takeover (inbound) direction.

Merchant replies on WhatsApp arrive here:
  POST /webhook/whatsapp → parse merchant text → reverse-lookup the bridged
  web session → inject the reply into the web chat history (the web user sees
  a real human reply). GET performs the Meta subscription verification.

This endpoint is deliberately not JWT-protected: it is called by Meta, which
cannot present a Shopify session token. Errors are swallowed and a 200 is
always returned so Meta does not retry the delivery indefinitely.
"""
import hashlib
import hmac
import json
import logging
import os
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.channels import get_adapter
from src.gateway.database import get_db
from src.gateway.services import bridge_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook", tags=["whatsapp"])

WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "abc123")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")


def _signature_ok(request: Request, raw_body: bytes) -> bool:
    """Verify Meta's X-Hub-Signature-256 when an app secret is configured.

    Meta signs every webhook POST with HMAC-SHA256 over the raw body using the
    app secret. In dev, with no secret configured, verification is skipped so
    local curl/Postman testing still works (same convention as WeChat).
    """
    if not WHATSAPP_APP_SECRET:
        return True
    header = request.headers.get("x-hub-signature-256", "")
    if not header.startswith("sha256="):
        return False
    expected = hmac.new(
        WHATSAPP_APP_SECRET.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(header[len("sha256="):], expected)


@router.get("/whatsapp")
async def verify_webhook(request: Request) -> Response:
    """Meta subscription verification: echo hub.challenge when token matches."""
    params = dict(request.query_params)
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == WHATSAPP_VERIFY_TOKEN:
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    logger.warning("[WhatsApp] Webhook verification failed: %s", params)
    return Response(content="Verification failed", status_code=403)


@router.post("/whatsapp")
async def receive_message(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """Merchant takeover inbound: inject the merchant's WhatsApp reply into
    the bridged web session."""
    try:
        raw = await request.body()
        if not _signature_ok(request, raw):
            logger.warning("[WhatsApp] Bad webhook signature — request ignored")
            return {"status": "ok"}
        data: dict[str, Any] = json.loads(raw or b"{}")
    except Exception:
        logger.exception("[WhatsApp] Failed to parse webhook body")
        return {"status": "ok"}

    adapter = get_adapter("whatsapp")
    if adapter is None:
        return {"status": "ok"}

    inbound = adapter.parse_webhook(data)
    if inbound is None:
        # statuses (delivery receipts), echo messages, non-text — nothing to do
        return {"status": "ok"}

    logger.info("[WhatsApp] Inbound merchant reply from=%s: %s", inbound.recipient_id, inbound.text[:100])
    try:
        result = await bridge_service.handle_merchant_reply(
            db,
            channel="whatsapp",
            recipient_id=inbound.recipient_id,
            text=inbound.text,
            message_id=inbound.message_id,
        )
        if result is None:
            logger.info(
                "[WhatsApp] Inbound from=%s ignored (no active bridge)", inbound.recipient_id
            )
    except Exception:
        logger.exception(
            "[WhatsApp] Error injecting merchant reply from=%s", inbound.recipient_id
        )
    return {"status": "ok"}
