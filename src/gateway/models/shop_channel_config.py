"""ShopChannelConfig ORM — shop_channel_config table.

Per-shop channel preferences, currently just the monitor-mode toggle: when
enabled, every user/AI message in every session is mirrored to the shop's
registered merchant channels in real time (without requiring a takeover).
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from src.gateway.models.chat_message import Base


class ShopChannelConfig(Base):
    __tablename__ = "shop_channel_config"

    shop_name: Mapped[str] = mapped_column(String(255), primary_key=True)
    monitor_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
