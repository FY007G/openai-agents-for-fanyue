"""HumanHandoff ORM model — human_handoff table.

Stores human-handoff requests submitted by the frontend after the consumer
confirms their email on the handoff card. Merchants query this via the
/api/human-handoff GET endpoint.
"""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from src.gateway.models.chat_message import Base


class HumanHandoffRecord(Base):
    __tablename__ = "human_handoff"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    shop_name: Mapped[str] = mapped_column(String(255), nullable=False)
    session_id: Mapped[str] = mapped_column(String(255), nullable=False)
    customer_id: Mapped[str | None] = mapped_column(String(255))
    customer_email: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255))
    urgency: Mapped[str | None] = mapped_column(String(50))
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    reply_language: Mapped[str | None] = mapped_column(String(20))
    agent_name: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_hh_shop_created", "shop_name", "created_at"),
        Index("idx_hh_session", "session_id"),
    )
