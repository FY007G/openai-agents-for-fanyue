"""Redis client wrapper — async JSON get/set with in-memory fallback.

If Redis is unavailable (not configured or connection fails), all operations
fall back to an in-memory dict so the service can still run locally.
"""
import json
import logging
from typing import Any

from src import config

logger = logging.getLogger(__name__)

_redis = None
_fallback_store: dict[str, str] = {}
_redis_available: bool | None = None


async def _get_redis():
    """Lazily initialize Redis connection. Returns None if unavailable."""
    global _redis, _redis_available

    if _redis_available is False:
        return None

    if _redis is not None:
        return _redis

    if not config.REDIS_URL:
        _redis_available = False
        return None

    try:
        import redis.asyncio as aioredis

        _redis = aioredis.from_url(config.REDIS_URL, decode_responses=True)
        # Test connectivity
        await _redis.ping()
        _redis_available = True
        logger.info("[Redis] Connected successfully")
        return _redis
    except Exception as e:
        logger.warning(f"[Redis] Connection failed, using in-memory fallback: {e}")
        _redis_available = False
        _redis = None
        return None


async def get_json(key: str) -> dict | list | None:
    """Get a JSON-serialized value from Redis (or in-memory fallback)."""
    r = await _get_redis()
    if r:
        try:
            raw = await r.get(key)
            if raw is None:
                return None
            return json.loads(raw)
        except Exception as e:
            logger.warning(f"[Redis] GET failed for key={key}: {e}")

    # Fallback
    raw = _fallback_store.get(key)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


async def lrange(key: str, start: int, stop: int) -> list[str]:
    """Return a range of list elements as strings (or [] on miss/failure)."""
    r = await _get_redis()
    if r:
        try:
            return await r.lrange(key, start, stop)
        except Exception as e:
            logger.warning(f"[Redis] LRANGE failed for key={key}: {e}")

    # In-memory fallback has no list semantics — backend only writes cart to Redis.
    return []


async def set_json(key: str, value: Any, ttl: int | None = None) -> None:
    """Set a JSON-serializable value in Redis (or in-memory fallback).

    Args:
        key: Redis key
        value: JSON-serializable value
        ttl: Time-to-live in seconds (None = no expiry)
    """
    serialized = json.dumps(value, default=str, ensure_ascii=False)
    r = await _get_redis()
    if r:
        try:
            if ttl:
                await r.set(key, serialized, ex=ttl)
            else:
                await r.set(key, serialized)
            return
        except Exception as e:
            logger.warning(f"[Redis] SET failed for key={key}: {e}")

    # Fallback
    _fallback_store[key] = serialized


async def delete(key: str) -> None:
    """Delete a key from Redis (or in-memory fallback)."""
    r = await _get_redis()
    if r:
        try:
            await r.delete(key)
            return
        except Exception as e:
            logger.warning(f"[Redis] DELETE failed for key={key}: {e}")

    _fallback_store.pop(key, None)


async def exists(key: str) -> bool:
    """Check if a key exists."""
    r = await _get_redis()
    if r:
        try:
            return bool(await r.exists(key))
        except Exception:
            pass

    return key in _fallback_store
