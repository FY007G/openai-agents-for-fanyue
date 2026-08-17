"""Pydantic schemas for chatbot settings."""
from typing import Any

from pydantic import BaseModel


class ChatbotSettingIn(BaseModel):
    """Write model — only include fields the merchant can edit."""
    persona: str | None = None
    communication_style: str | None = None
    bot_name: str | None = None
    shop_title: str | None = None
    is_open: bool | None = None
    is_live_chat_open: bool | None = None
    live_chat_time_ranges: dict[str, Any] | None = None
    timezone: str | None = None
    welcome_words: str | None = None
    preset_questions: list[dict[str, Any]] | None = None
    show_greeting_bubble: bool | None = None
    theme: str | None = None
    bot_avatar_type: str | None = None
    bot_avatar_url: str | None = None
    trigger_icon_url: str | None = None
    trigger_label: str | None = None
    trigger_color: str | None = None
    position: str | None = None
    social_media: list[dict[str, Any]] | None = None
    live_chat_name: str | None = None
    live_chat_avatar: str | None = None
    enable_email: bool | None = None
    email_address: str | None = None


class ChatbotSettingOut(BaseModel):
    persona: str | None = None
    communication_style: str | None = None
    bot_name: str | None = None
    shop_title: str | None = None
    is_open: bool | None = None
    is_live_chat_open: bool | None = None
    live_chat_time_ranges: dict[str, Any] | None = None
    timezone: str | None = None
    welcome_words: str | None = None
    preset_questions: list[dict[str, Any]] | None = None
    show_greeting_bubble: bool | None = None
    theme: str | None = None
    bot_avatar_type: str | None = None
    bot_avatar_url: str | None = None
    trigger_icon_url: str | None = None
    trigger_label: str | None = None
    trigger_color: str | None = None
    position: str | None = None
    social_media: list[dict[str, Any]] | None = None
    live_chat_name: str | None = None
    live_chat_avatar: str | None = None
    enable_email: bool | None = None
    email_address: str | None = None
