"""In-process SSE broadcaster — asyncio.Queue per shop, replicating Node.js EventEmitter pattern."""
import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

# shop_name → list of subscriber queues
_subscribers: dict[str, list[asyncio.Queue]] = {}


def subscribe(shop: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    _subscribers.setdefault(shop, []).append(q)
    return q


def unsubscribe(shop: str, q: asyncio.Queue) -> None:
    queues = _subscribers.get(shop, [])
    if q in queues:
        queues.remove(q)
    if not queues:
        _subscribers.pop(shop, None)


def publish(shop: str, event: dict[str, Any]) -> None:
    queues = _subscribers.get(shop, [])
    for q in queues:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            logger.warning("[Broadcaster] Queue full for shop=%s, dropping event", shop)
