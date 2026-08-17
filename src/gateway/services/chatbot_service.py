"""Chatbot setting service — read/write chatbot_settings table."""
import json
import logging
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.models.chatbot_setting import ChatbotSetting
from src.gateway.schemas.chatbot import ChatbotSettingOut

logger = logging.getLogger(__name__)


async def get_setting(db: AsyncSession, shop_name: str) -> ChatbotSetting | None:
    stmt = select(ChatbotSetting).where(ChatbotSetting.shop_name == shop_name).limit(1)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


def setting_to_out(s: ChatbotSetting) -> ChatbotSettingOut:
    return ChatbotSettingOut(
        persona=s.persona,
        communication_style=s.communication_style,
        bot_name=s.bot_name,
        shop_title=s.shop_title,
        is_open=s.is_open,
        is_live_chat_open=s.is_live_chat_open,
        live_chat_time_ranges=_parse_json(s.live_chat_time_ranges),
        timezone=s.timezone,
        welcome_words=s.welcome_words,
        preset_questions=_parse_delimited_json(s.preset_questions),
        show_greeting_bubble=s.show_greeting_bubble,
        theme=str(s.theme) if s.theme is not None else None,
        bot_avatar_type=str(s.bot_avatar_type) if s.bot_avatar_type is not None else None,
        bot_avatar_url=s.bot_avatar_url,
        trigger_icon_url=s.trigger_icon_url,
        trigger_label=s.trigger_label,
        trigger_color=str(s.trigger_color) if s.trigger_color is not None else None,
        position=str(s.position) if s.position is not None else None,
        social_media=_parse_delimited_json(s.social_media),
        live_chat_name=s.live_chat_name,
        live_chat_avatar=s.live_chat_avatar,
        enable_email=s.enable_email,
        email_address=s.email_address,
    )


async def upsert_setting(db: AsyncSession, shop_name: str, data: dict) -> ChatbotSetting:
    """Insert or update chatbot settings."""
    stmt = select(ChatbotSetting).where(ChatbotSetting.shop_name == shop_name).limit(1)
    result = await db.execute(stmt)
    setting = result.scalar_one_or_none()

    now = int(time.time())
    if setting is None:
        setting = ChatbotSetting(shop_name=shop_name, create_at=now, update_at=now)
        db.add(setting)

    # Map incoming fields to columns
    field_map = {
        "persona", "communication_style", "bot_name", "shop_title",
        "is_open", "is_live_chat_open", "timezone", "welcome_words",
        "show_greeting_bubble", "bot_avatar_type", "bot_avatar_url",
        "trigger_icon_url", "trigger_label", "bot_avatar_url",
        "live_chat_name", "live_chat_avatar", "enable_email", "email_address",
    }

    for key, value in data.items():
        if value is None:
            continue
        if key in field_map and hasattr(setting, key):
            setattr(setting, key, value)
        elif key == "theme":
            setting.theme = str(value)
        elif key == "trigger_color":
            setting.trigger_color = str(value)
        elif key == "position":
            setting.position = int(value) if isinstance(value, (int, float)) else value
        elif key == "live_chat_time_ranges":
            setting.live_chat_time_ranges = json.dumps(value) if isinstance(value, dict) else value
        elif key == "preset_questions":
            setting.preset_questions = _serialize_list(value)
        elif key == "social_media":
            setting.social_media = _serialize_list(value)

    setting.update_at = now
    await db.commit()
    await db.refresh(setting)
    return setting


def _parse_json(raw: str | None) -> dict | None:
    if not raw:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        result = json.loads(raw)
        return result if isinstance(result, dict) else None
    except (json.JSONDecodeError, TypeError):
        return None


def _parse_delimited_json(raw: str | list | None) -> list[dict] | None:
    if not raw:
        return None
    if isinstance(raw, list):
        return raw
    parts = raw.split("|||")
    result = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        try:
            obj = json.loads(part)
            if isinstance(obj, dict):
                result.append(obj)
        except (json.JSONDecodeError, TypeError):
            pass
    return result or None


def _serialize_list(items: list | None) -> str | None:
    if not items:
        return None
    return "|||".join(json.dumps(item) for item in items)
