"""ConversationRef ORM — conversation_ref table.

Maps every web chat session (shop_name + session_id) to a merchant-facing
short code (its autoincrement id). This lets the merchant pull any session's
history ("查看 #id") or watch it in monitor mode, regardless of whether a
human-handoff takeover exists.
"""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from src.gateway.models.chat_message import Base


class ConversationRef(Base):
    __tablename__ = "conversation_ref"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    shop_name: Mapped[str] = mapped_column(String(255), nullable=False)
    session_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # Customer identity captured when the session is first registered, so the
    # merchant can list "which sessions a customer opened".
    customer_id: Mapped[str | None] = mapped_column(String(255))
    # Per-session live mirror opt-in ("关注 #id" / "实时 #id").
    subscribed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint(
            "shop_name", "session_id",
            name="uq_cref_shop_session",
        ),
        Index("idx_cref_shop_customer", "shop_name", "customer_id"),
    )
