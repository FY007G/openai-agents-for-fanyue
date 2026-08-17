"""Shop Settings — loads per-shop bot configuration from chatbot_settings table.

Caches settings in memory with a configurable TTL to avoid hitting
MySQL on every request.  Thread-safe via asyncio.Lock.

Follows the same pattern as ShopRegistry.
"""
import json
import logging
import time
from datetime import datetime, time as dt_time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiomysql
from pydantic import BaseModel, Field

from src import config

logger = logging.getLogger(__name__)

_DEFAULT_TTL = 300  # 5 minutes


# ── Data model ──────────────────────────────────────────────────────────


class ShopSettings(BaseModel):
    """Per-shop bot configuration from chatbot_settings table."""

    # Persona & style → injected into agent instructions
    persona: str | None = None
    communication_style: str | None = None
    bot_name: str | None = None
    shop_title: str | None = None

    # Live chat → affects transfer_to_human
    is_open: bool = True
    is_live_chat_open: bool = True
    live_chat_time_ranges: dict[str, Any] | None = None
    timezone: str = "UTC"

    # Greeting & FAQ
    welcome_words: str | None = None
    preset_questions: list[dict[str, Any]] | None = None
    show_greeting_bubble: bool = True

    # UI passthrough → sent to frontend, not consumed by agents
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
    enable_email: bool = False
    email_address: str | None = None

    # Coupon exposure whitelist —商家勾选暴露的优惠码
    # {type: int (0=全部暴露, !=0=按 coupons 白名单), coupons: [{id, title, code}]}
    coupon_sync: dict[str, Any] | None = None


# ── Store ───────────────────────────────────────────────────────────────


class ShopSettingsStore:
    """Async shop settings registry backed by MySQL."""

    def __init__(self, ttl: int = _DEFAULT_TTL) -> None:
        self._cache: dict[str, tuple[float, ShopSettings]] = {}
        self._ttl = ttl
        self._pool: aiomysql.Pool | None = None
        self._lock = None  # created lazily (asyncio.Lock needs running loop)

    def _get_lock(self):
        import asyncio
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    async def _ensure_pool(self) -> aiomysql.Pool:
        if self._pool is None or self._pool._closed:
            self._pool = await aiomysql.create_pool(
                host=config.MYSQL_HOST,
                port=config.MYSQL_PORT,
                user=config.MYSQL_USER,
                password=config.MYSQL_PASSWORD,
                db=config.MYSQL_DATABASE,
                autocommit=True,
                minsize=config.MYSQL_POOL_MIN_SIZE,
                maxsize=config.MYSQL_POOL_MAX_SIZE,
                connect_timeout=config.MYSQL_CONNECT_TIMEOUT,
                charset="utf8mb4",
            )
        return self._pool

    async def get_settings(self, shop_name: str) -> ShopSettings:
        """Return settings for *shop_name*, querying MySQL on cache miss."""
        entry = self._cache.get(shop_name)
        if entry and time.monotonic() - entry[0] < self._ttl:
            return entry[1]

        async with self._get_lock():
            # Double-check after acquiring lock
            entry = self._cache.get(shop_name)
            if entry and time.monotonic() - entry[0] < self._ttl:
                return entry[1]

            settings = await self._query_mysql(shop_name)
            self._cache[shop_name] = (time.monotonic(), settings)
            return settings

    async def _query_mysql(self, shop_name: str) -> ShopSettings:
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(
                    "SELECT persona, communication_style, bot_name, shop_title, "
                    "is_open, is_live_chat_open, live_chat_time_ranges, timezone, "
                    "welcome_words, preset_questions, show_greeting_bubble, "
                    "theme, bot_avatar_type, bot_avatar_url, trigger_icon_url, "
                    "trigger_label, trigger_color, `position`, social_media, "
                    "live_chat_name, live_chat_avatar, enable_email, email_address, "
                    "coupon_sync "
                    "FROM chatbot_settings WHERE shop_name = %s LIMIT 1",
                    (shop_name,),
                )
                row = await cur.fetchone()

        if not row:
            raise ShopSettingsNotFoundError(
                f"Settings not found for shop '{shop_name}'"
            )

        return _row_to_settings(row)

    async def close(self) -> None:
        if self._pool and not self._pool._closed:
            self._pool.close()
            await self._pool.wait_closed()


# ── Row → ShopSettings conversion ──────────────────────────────────────


def _coerce_str(value: Any) -> str | None:
    """Coerce a MySQL column value to str | None for Pydantic str fields.

    MySQL may return int/float for columns that the app expects as strings
    (e.g. position=0, trigger_color=255). Convert gracefully instead of
    failing Pydantic validation.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _row_to_settings(row: dict) -> ShopSettings:
    """Convert a MySQL row dict to a ShopSettings instance with parsing."""
    # Parse live_chat_time_ranges (stored as JSON string or JSON column)
    time_ranges = _parse_json_field(row.get("live_chat_time_ranges"))

    # Parse preset_questions (||| delimited JSON objects or JSON column)
    preset_questions = _parse_preset_questions(row.get("preset_questions"))

    # Parse social_media (||| delimited JSON objects or JSON column)
    social_media = _parse_preset_questions(row.get("social_media"))

    return ShopSettings(
        persona=row.get("persona"),
        communication_style=row.get("communication_style"),
        bot_name=row.get("bot_name"),
        shop_title=row.get("shop_title"),
        is_open=bool(row.get("is_open", 1)),
        is_live_chat_open=bool(row.get("is_live_chat_open", 1)),
        live_chat_time_ranges=time_ranges,
        timezone=row.get("timezone") or "UTC",
        welcome_words=row.get("welcome_words"),
        preset_questions=preset_questions,
        show_greeting_bubble=bool(row.get("show_greeting_bubble", 1)),
        theme=_coerce_str(row.get("theme")),
        bot_avatar_type=_coerce_str(row.get("bot_avatar_type")),
        bot_avatar_url=_coerce_str(row.get("bot_avatar_url")),
        trigger_icon_url=_coerce_str(row.get("trigger_icon_url")),
        trigger_label=_coerce_str(row.get("trigger_label")),
        trigger_color=_coerce_str(row.get("trigger_color")),
        position=_coerce_str(row.get("position")),
        social_media=social_media,
        live_chat_name=row.get("live_chat_name"),
        live_chat_avatar=row.get("live_chat_avatar"),
        enable_email=bool(row.get("enable_email", 0)),
        email_address=row.get("email_address"),
        coupon_sync=_parse_coupon_sync(row.get("coupon_sync")),
    )


def _parse_json_field(raw: str | dict | None) -> dict | None:
    """Parse a JSON string field from MySQL. Returns None on failure.

    Handles both string (TEXT column) and dict (JSON column) inputs,
    since aiomysql may return either depending on column type.
    """
    if not raw:
        return None
    # MySQL JSON column may return already-parsed dict
    if isinstance(raw, dict):
        return raw
    try:
        result = json.loads(raw)
        return result if isinstance(result, dict) else None
    except (json.JSONDecodeError, TypeError):
        safe_preview = str(raw)[:200]
        logger.warning("[ShopSettings] Failed to parse JSON field: %s", safe_preview)
        return None


def _parse_coupon_sync(raw: str | dict | None) -> dict | None:
    """Parse coupon_sync column. Expected shape: {type: int, coupons: [{id, title, code}]}."""
    parsed = _parse_json_field(raw)
    if parsed is None:
        return None
    # Tolerate missing/empty coupons list; type defaults to 0 (no whitelist)
    if "type" not in parsed and "coupons" not in parsed:
        return None
    return parsed


def _parse_preset_questions(raw: str | list | None) -> list[dict] | None:
    """Parse ||| delimited JSON objects. Returns None if nothing parseable.

    Handles both string (TEXT column) and list (JSON column) inputs.
    """
    if not raw:
        return None
    # MySQL JSON column may return already-parsed list
    if isinstance(raw, list):
        result = []
        for item in raw:
            if isinstance(item, dict):
                q = str(item.get("question", "")).strip()
                a = str(item.get("answer", "")).strip()
                if q and a:
                    result.append({"question": q, "answer": a})
                elif any(k in item for k in ("type", "value", "name")):
                    # social_media items: pass through as-is
                    result.append(item)
        return result or None
    parts = raw.split("|||")
    result = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        try:
            obj = json.loads(part)
            if isinstance(obj, dict):
                q = obj.get("question", "").strip()
                a = obj.get("answer", "").strip()
                if q and a:
                    result.append({"question": q, "answer": a})
                elif any(k in obj for k in ("type", "value", "name")):
                    result.append(obj)
        except (json.JSONDecodeError, TypeError):
            safe_preview = str(part)[:100]
            logger.warning(
                "[ShopSettings] Skipping unparseable segment: %s",
                safe_preview,
            )
    return result or None


# ── Business hours check ────────────────────────────────────────────────


def is_live_chat_available(settings: ShopSettings) -> tuple[bool, str]:
    """Check if live chat is available based on settings.

    Returns (is_available, reason_message).
    """
    if not settings.is_open:
        return False, "The chatbot service is currently unavailable."
    if not settings.is_live_chat_open:
        return False, "Live chat is currently unavailable."
    if not settings.live_chat_time_ranges:
        return True, ""  # No schedule = 24/7

    # Resolve timezone
    try:
        tz = ZoneInfo(settings.timezone or "UTC")
    except ZoneInfoNotFoundError:
        logger.warning(
            "[ShopSettings] Unknown timezone '%s', falling back to UTC",
            settings.timezone,
        )
        tz = ZoneInfo("UTC")

    now = datetime.now(tz)
    day_name = now.strftime("%A").lower()
    current_time = now.time()

    day_schedule = settings.live_chat_time_ranges.get(day_name)
    if not day_schedule:
        return False, f"Live chat is not available on {day_name.capitalize()}."

    start_str = day_schedule.get("start")
    end_str = day_schedule.get("end")
    if not start_str or not end_str:
        return True, ""  # Malformed entry, allow by default

    try:
        start_time = _parse_time(start_str)
        end_time = _parse_time(end_str)
        if start_time <= current_time <= end_time:
            return True, ""
        else:
            return False, (
                f"Our live chat hours today are {start_str}–{end_str} "
                f"({settings.timezone})."
            )
    except (ValueError, IndexError):
        return True, ""  # Parse failure, allow by default


def _parse_time(time_str: str) -> dt_time:
    """Parse 'HH:MM' string to datetime.time."""
    parts = time_str.strip().split(":")
    return dt_time(int(parts[0]), int(parts[1]))


# ── Alternative contacts from social_media ──────────────────────────────


def build_alt_contacts(settings: ShopSettings) -> str:
    """Build alternative contact methods text from social_media config."""
    if not settings.social_media:
        return ""
    lines = []
    for item in settings.social_media:
        sm_type = item.get("type", "")
        value = item.get("value", "")
        name = item.get("name", sm_type)
        if not value:
            continue
        area_code = item.get("areaCode", "")
        if sm_type in ("whatsapp", "phone"):
            lines.append(f"- {name}: {area_code}{value}")
        else:
            lines.append(f"- {name}: {value}")
    return "\n".join(lines)


# ── Exceptions ──────────────────────────────────────────────────────────


class ShopSettingsNotFoundError(Exception):
    """Raised when settings are not found for a shop_name."""


# ── Module-level singleton ──────────────────────────────────────────────

_store: ShopSettingsStore | None = None


def get_shop_settings_store() -> ShopSettingsStore:
    global _store
    if _store is None:
        _store = ShopSettingsStore()
    return _store
