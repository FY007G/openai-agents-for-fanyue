"""Merchant-side Messenger adapter (Facebook Page messaging API).

Outbound:  POST /v21.0/me/messages with the Page Access Token to push
           mirrored web-chat messages to the merchant's Messenger chat.
Inbound:   parse a Messenger webhook payload into the merchant's reply.

Credentials come from the MESSENGER_PAGE_ACCESS_TOKEN env var (the
MESSENGER_VERIFY_TOKEN used for webhook subscription is read by the router).
"""
import logging
import os

import httpx

from src.gateway.channels.base import ChannelAdapter, InboundMessage

logger = logging.getLogger(__name__)

GRAPH_API_VERSION = "v21.0"
GRAPH_API_BASE = "https://graph.facebook.com"


class MessengerChannelAdapter(ChannelAdapter):
    channel = "messenger"

    async def send_text(self, recipient_id: str, text: str) -> bool:
        token = os.getenv("MESSENGER_PAGE_ACCESS_TOKEN", "")
        if not token:
            logger.warning("[Messenger] MESSENGER_PAGE_ACCESS_TOKEN not set — mirror skipped")
            return False

        url = f"{GRAPH_API_BASE}/{GRAPH_API_VERSION}/me/messages"
        payload = {"recipient": {"id": recipient_id}, "message": {"text": text}}
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                body = resp.json()
        except Exception:
            logger.exception("[Messenger] send_text transport error to=%s", recipient_id)
            return False
        if resp.status_code != 200 or body.get("error"):
            logger.error(
                "[Messenger] send_text failed (%d) to=%s: %s",
                resp.status_code, recipient_id, str(body)[:300],
            )
            return False
        return True

    def parse_webhook(self, payload: dict) -> InboundMessage | None:
        try:
            for entry in payload.get("entry") or []:
                for msg in entry.get("messaging") or []:
                    message = msg.get("message") or {}
                    sender_id = ((msg.get("sender") or {}).get("id") or "").strip()
                    text = (message.get("text") or "").strip()
                    mid = (message.get("mid") or "").strip()
                    # Skip echo messages (the Page's own outbound), receipts and
                    # anything that is not a plain text message from a user.
                    if message.get("is_echo") or not text or not sender_id:
                        continue
                    return InboundMessage(
                        channel=self.channel,
                        recipient_id=sender_id,
                        text=text,
                        message_id=mid,
                    )
        except Exception:
            logger.exception("[Messenger] Malformed webhook payload")
            return None
        return None
