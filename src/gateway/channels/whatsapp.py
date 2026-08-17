"""Merchant-side WhatsApp adapter (WhatsApp Business Cloud API).

Outbound:  POST /v18.0/{WHATSAPP_PHONE_NUMBER_ID}/messages to push mirrored
           web-chat messages to the merchant's WhatsApp number.
Inbound:   parse a Meta webhook payload into the merchant's reply, so it can
           be injected back into the bridged web session.

Credentials come from WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID env
vars (same ones used by the sandbox test setup).
"""
import logging
import os

import httpx

from src.gateway.channels.base import ChannelAdapter, InboundMessage

logger = logging.getLogger(__name__)

GRAPH_API_VERSION = "v18.0"
GRAPH_API_BASE = "https://graph.facebook.com"


class WhatsAppChannelAdapter(ChannelAdapter):
    channel = "whatsapp"

    async def send_text(self, recipient_id: str, text: str) -> bool:
        phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
        token = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
        if not phone_number_id or not token:
            logger.warning(
                "[WhatsApp] WHATSAPP_PHONE_NUMBER_ID/WHATSAPP_ACCESS_TOKEN not set — mirror skipped"
            )
            return False

        url = f"{GRAPH_API_BASE}/{GRAPH_API_VERSION}/{phone_number_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": recipient_id,
            "type": "text",
            "text": {"body": text},
        }
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
        except Exception:
            logger.exception("[WhatsApp] send_text transport error to=%s", recipient_id)
            return False
        if resp.status_code != 200:
            logger.error(
                "[WhatsApp] send_text returned %d to=%s: %s",
                resp.status_code, recipient_id, resp.text[:300],
            )
            return False
        return True

    def parse_webhook(self, payload: dict) -> InboundMessage | None:
        try:
            entry = (payload.get("entry") or [{}])[0]
            changes = (entry.get("changes") or [{}])[0]
            value = changes.get("value") or {}
            messages = value.get("messages") or []
        except Exception:
            logger.exception("[WhatsApp] Malformed webhook payload")
            return None

        for msg in messages:
            msg_type = msg.get("type")
            text = ((msg.get("text") or {}).get("body") or "").strip()
            recipient_id = (msg.get("from") or "").strip()
            message_id = (msg.get("id") or "").strip()
            if msg_type != "text" or not text or not recipient_id:
                continue
            return InboundMessage(
                channel=self.channel,
                recipient_id=recipient_id,
                text=text,
                message_id=message_id,
            )
        return None
