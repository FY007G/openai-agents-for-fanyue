"""MerchantChannelBinding ORM — merchant_channel_binding table.

Maps a merchant's channel identity (WhatsApp number / Messenger PSID / WeChat
openid) to the shop it belongs to. Inbound channel webhooks only know
(channel, recipient_id); this mapping lets lazy-binding claim the right shop's
pending takeover instead of the oldest pending one across all shops.
"""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from src.gateway.models.chat_message import Base


class MerchantChannelBinding(Base):
    __tablename__ = "merchant_channel_binding"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    shop_name: Mapped[str] = mapped_column(String(255), nullable=False)
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    channel_recipient_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # The takeover the merchant is currently focused on: bare replies go to
    # this session until the merchant targets another one or ends it.
    focused_bridge_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint(
            "channel", "channel_recipient_id",
            name="uq_mcb_channel_recipient",
        ),
    )
