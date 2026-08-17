"""Behavior tracking ORM models — visitor_sessions, behavior_events, metrics_hourly, action_feedback."""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from src.gateway.models.chat_message import Base


class VisitorSession(Base):
    __tablename__ = "visitor_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    shop: Mapped[str] = mapped_column(String(255), nullable=False)
    visitor_id: Mapped[str] = mapped_column(String(255), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(512))
    referrer: Mapped[str | None] = mapped_column(String(2048))
    landing_page: Mapped[str | None] = mapped_column(String(2048))
    ip: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        Index("idx_vs_shop_visitor", "shop", "visitor_id"),
    )


class BehaviorEvent(Base):
    __tablename__ = "behavior_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    shop: Mapped[str] = mapped_column(String(255), nullable=False)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pixel")
    product_id: Mapped[str | None] = mapped_column(String(255))
    product_title: Mapped[str | None] = mapped_column(String(500))
    variant_id: Mapped[str | None] = mapped_column(String(255))
    query: Mapped[str | None] = mapped_column(String(1000))
    cart_token: Mapped[str | None] = mapped_column(String(255))
    order_id: Mapped[str | None] = mapped_column(String(255))
    value: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(10))
    page_url: Mapped[str | None] = mapped_column(String(2048))
    page_title: Mapped[str | None] = mapped_column(String(500))
    event_metadata: Mapped[str | None] = mapped_column("metadata", Text)
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, server_default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        Index("idx_be_shop_event", "shop", "event_type"),
        Index("idx_be_shop_created", "shop", "created_at"),
        Index("idx_be_session", "session_id"),
    )


class MetricHourly(Base):
    __tablename__ = "metrics_hourly"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    shop: Mapped[str] = mapped_column(String(255), nullable=False)
    hour_bucket: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, server_default="")
    source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pixel")
    count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    sum_value: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "shop", "hour_bucket", "event_type", "currency", "source",
            name="uq_metrics_shop_hour_type_currency_source",
        ),
        Index("idx_mh_shop_hour", "shop", "hour_bucket"),
    )


class ActionFeedback(Base):
    __tablename__ = "action_feedback"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    shop: Mapped[str] = mapped_column(String(255), nullable=False)
    action_id: Mapped[str | None] = mapped_column(String(255))
    visitor_id: Mapped[str | None] = mapped_column(String(255))
    session_id: Mapped[str | None] = mapped_column(String(255))
    feedback_type: Mapped[str] = mapped_column(String(50), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
