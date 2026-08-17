"""EventAnalysis ORM models — event_streams + action_logs tables."""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from src.gateway.models.chat_message import Base


class EventStreamRecord(Base):
    __tablename__ = "event_streams"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    shop_name: Mapped[str] = mapped_column(String(255), nullable=False)
    customer_id: Mapped[str | None] = mapped_column(String(255))
    customer_email: Mapped[str | None] = mapped_column(String(255))
    session_id: Mapped[str | None] = mapped_column(String(255))
    stream_trigger: Mapped[str | None] = mapped_column(String(100))
    events_json: Mapped[str] = mapped_column(Text, nullable=False)
    analysis_summary: Mapped[str | None] = mapped_column(Text)
    skipped_reason: Mapped[str | None] = mapped_column(String(100))
    action_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_es_shop_created", "shop_name", "created_at"),
    )


class ActionLogRecord(Base):
    __tablename__ = "action_logs"

    action_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shop_name: Mapped[str] = mapped_column(String(255), nullable=False)
    customer_id: Mapped[str | None] = mapped_column(String(255))
    customer_email: Mapped[str | None] = mapped_column(String(255))
    trigger_event_ids: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_event_types: Mapped[str] = mapped_column(Text, nullable=False)
    action_type: Mapped[str] = mapped_column(String(20), nullable=False)
    action_content: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_al_shop_status", "shop_name", "status"),
        Index("idx_al_customer", "customer_id", "created_at"),
    )
