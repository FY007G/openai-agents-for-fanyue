"""BridgeConversation ORM — bridge_conversation table.

Maps a web chat session (session_id) to a merchant-side channel conversation
(e.g. WhatsApp number). Created when a merchant takes over a human-handoff
request from their phone app; drives the takeover state machine:

    status   active = merchant takeover in progress (AI paused)
             ended  = takeover finished, AI may resume
    ai_paused = whether the AI agent is paused while the merchant replies
"""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from src.gateway.models.chat_message import Base


class BridgeConversation(Base):
    __tablename__ = "bridge_conversation"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    shop_name: Mapped[str] = mapped_column(String(255), nullable=False)
    session_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # merchant-side channel identifier, e.g. the merchant's WhatsApp phone number
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    channel_recipient_id: Mapped[str | None] = mapped_column(String(255))
    # active / ended
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    ai_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # human-handoff conversation summary (LLM-generated), pushed to the merchant
    # as intro context when a pending takeover is lazy-bound by their first message
    summary: Mapped[str | None] = mapped_column(Text)
    # customer identity from the handoff (email preferred), shown in the intro so
    # the merchant knows who requested the transfer
    customer_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        Index("idx_bc_shop_session", "shop_name", "session_id"),
        Index("idx_bc_channel_recipient", "channel", "channel_recipient_id"),
    )
