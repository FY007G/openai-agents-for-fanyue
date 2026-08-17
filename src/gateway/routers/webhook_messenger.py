"""Messenger Platform webhook — merchant takeover (inbound) direction.

Merchant replies in the Page's Messenger chat arrive here:
  POST /webhook/messenger → parse merchant text → reverse-lookup the bridged
  web session → inject the reply into the web chat history (the web user sees
  a real human reply).
GET performs the Facebook callback verification handshake.

Not JWT-protected by design — Facebook cannot present a Shopify session
token. Errors are swallowed and 200 is always returned so Meta does not
retry deliveries indefinitely.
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

router = APIRouter(prefix="/webhook", tags=["messenger"])

MESSENGER_VERIFY_TOKEN = os.getenv("MESSENGER_VERIFY_TOKEN", "abc123")
MESSENGER_APP_SECRET = os.getenv("MESSENGER_APP_SECRET", "")


def _signature_ok(request: Request, raw_body: bytes) -> bool:
    """Verify Meta's X-Hub-Signature-256 when an app secret is configured.

    Meta signs every webhook POST with HMAC-SHA256 over the raw body using the
    app secret. In dev, with no secret configured, verification is skipped so
    local curl/Postman testing still works (same convention as WeChat).
    """
    if not MESSENGER_APP_SECRET:
        return True
    header = request.headers.get("x-hub-signature-256", "")
    if not header.startswith("sha256="):
        return False
    expected = hmac.new(
        MESSENGER_APP_SECRET.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(header[len("sha256="):], expected)


@router.get("/messenger")
async def verify_webhook(request: Request) -> Response:
    """Facebook callback verification: echo hub.challenge when token matches."""
    params = dict(request.query_params)
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == MESSENGER_VERIFY_TOKEN:
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    logger.warning("[Messenger] Webhook verification failed: %s", params)
    return Response(content="Verification failed", status_code=403)


@router.post("/messenger")
async def receive_message(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """Merchant takeover inbound: inject the merchant's Messenger reply into
    the bridged web session."""
    try:
        raw = await request.body()
        if not _signature_ok(request, raw):
            logger.warning("[Messenger] Bad webhook signature — request ignored")
            return {"status": "ok"}
        data: dict[str, Any] = json.loads(raw or b"{}")
    except Exception:
        logger.exception("[Messenger] Failed to parse webhook body")
        return {"status": "ok"}

    adapter = get_adapter("messenger")
    if adapter is None:
        return {"status": "ok"}

    inbound = adapter.parse_webhook(data)
    if inbound is None:
        # echo messages, delivery/read receipts, non-text — nothing to do
        return {"status": "ok"}

    logger.info(
        "[Messenger] Inbound merchant reply from=%s: %s", inbound.recipient_id, inbound.text[:100]
    )
    try:
        result = await bridge_service.handle_merchant_reply(
            db,
            channel="messenger",
            recipient_id=inbound.recipient_id,
            text=inbound.text,
            message_id=inbound.message_id,
        )
        if result is None:
            logger.info(
                "[Messenger] Inbound from=%s ignored (no active bridge)", inbound.recipient_id
            )
    except Exception:
        logger.exception(
            "[Messenger] Error injecting merchant reply from=%s", inbound.recipient_id
        )
    return {"status": "ok"}
