"""ChatbotSetting ORM — maps existing chatbot_settings table (Go chatbot-api schema)."""
from sqlalchemy import BigInteger, Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.gateway.models.chat_message import Base


class ChatbotSetting(Base):
    __tablename__ = "chatbot_settings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    shop_name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    theme: Mapped[str | None] = mapped_column(String(10))
    im_id: Mapped[str | None] = mapped_column(String(20))
    bot_avatar_type: Mapped[str | None] = mapped_column(String(255))
    bot_avatar_url: Mapped[str | None] = mapped_column(Text)
    bot_name: Mapped[str | None] = mapped_column(String(255))
    live_chat_name: Mapped[str | None] = mapped_column(String(255))
    live_chat_avatar: Mapped[str | None] = mapped_column(Text)
    trigger_icon_type: Mapped[str | None] = mapped_column(String(255))
    trigger_icon_url: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int | None] = mapped_column(Integer)
    powered_removed: Mapped[bool] = mapped_column(Boolean, default=False)
    social_media: Mapped[str | None] = mapped_column(Text)
    welcome_words: Mapped[str | None] = mapped_column(Text)
    preset_questions: Mapped[str | None] = mapped_column(Text)
    is_open: Mapped[bool] = mapped_column(Boolean, default=False)
    live_chat_time_ranges: Mapped[str | None] = mapped_column(String(1000))
    timezone: Mapped[str | None] = mapped_column(String(255))
    is_live_chat_open: Mapped[bool] = mapped_column(Boolean, default=True)
    upload_bot_avatars: Mapped[str | None] = mapped_column(Text)
    upload_trigger_icons: Mapped[str | None] = mapped_column(Text)
    upload_live_chat_avatars: Mapped[str | None] = mapped_column(Text)
    trigger_label: Mapped[str | None] = mapped_column(String(255))
    trigger_color: Mapped[str | None] = mapped_column(String(255))
    shop_title: Mapped[str | None] = mapped_column(String(255))
    create_at: Mapped[int | None] = mapped_column(BigInteger)
    update_at: Mapped[int | None] = mapped_column(BigInteger)
    # Added via manual ALTER TABLE (not in Go struct but queried by Python)
    persona: Mapped[str | None] = mapped_column(Text)
    communication_style: Mapped[str | None] = mapped_column(Text)
    show_greeting_bubble: Mapped[bool] = mapped_column(Boolean, default=True)
    enable_email: Mapped[bool] = mapped_column(Boolean, default=False)
    email_address: Mapped[str | None] = mapped_column(String(255))
