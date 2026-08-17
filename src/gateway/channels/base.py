"""Channel adapter interface — one adapter per merchant-side channel.

An adapter has two responsibilities:

- outbound (mirror): push web-chat messages to the merchant's phone app
  conversation (e.g. a WhatsApp chat with the merchant number);
- inbound (takeover): parse a channel webhook payload into a merchant reply
  that can be injected back into the originating web session.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class InboundMessage:
    """A merchant reply parsed out of a channel webhook."""
    channel: str
    recipient_id: str   # channel-side id of the merchant sender (e.g. WhatsApp number)
    text: str
    message_id: str     # channel message id — used for dedup on redelivery


class ChannelAdapter(ABC):
    """Interface implemented by every merchant channel adapter."""

    channel: str = "base"

    @abstractmethod
    async def send_text(self, recipient_id: str, text: str) -> bool:
        """Push a plain-text message to the merchant on this channel.

        Returns True on success; must never raise (callers treat failure as
        non-fatal so the web chat keeps working even if mirroring fails).
        """

    @abstractmethod
    def parse_webhook(self, payload: dict) -> InboundMessage | None:
        """Extract a merchant text reply from a webhook payload.

        Returns None for non-text / non-message payloads (delivery receipts,
        status updates, echo messages, ...).
        """
