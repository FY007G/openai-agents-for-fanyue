"""In-process SSE broadcaster for action delivery — per (shop, visitor_id).

Site message actions are pushed to the specific visitor's browser that is
subscribed to this (shop, visitor_id) stream. Email actions do not use this
channel (delivered via SMTP by the gateway directly).

Multi-instance limitation: broadcast is in-memory (asyncio.Queue per
subscriber). If the gateway runs multiple replicas, an approve handled by
replica A will not reach an SSE connection on replica B. Same limitation as
metrics_broadcaster. TODO: migrate to Redis pub/sub for cross-instance
delivery.
"""
import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

# shop_name → {visitor_id → list of subscriber queues}
_subscribers: dict[str, dict[str, list[asyncio.Queue]]] = {}


def subscribe(shop: str, visitor_id: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    _subscribers.setdefault(shop, {}).setdefault(visitor_id, []).append(q)
    return q


def unsubscribe(shop: str, visitor_id: str, q: asyncio.Queue) -> None:
    visitors = _subscribers.get(shop, {})
    queues = visitors.get(visitor_id, [])
    if q in queues:
        queues.remove(q)
    if not queues:
        visitors.pop(visitor_id, None)
    if not visitors:
        _subscribers.pop(shop, None)


def publish(shop: str, visitor_id: str, event: dict[str, Any]) -> None:
    """Push an event to all subscribers of (shop, visitor_id).

    Returns silently if no subscribers (e.g. user offline — action stays in
    DB and can be pulled via /actions/pending on next reconnect).
    """
    queues = _subscribers.get(shop, {}).get(visitor_id, [])
    for q in queues:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            logger.warning(
                "[ActionBroadcaster] Queue full for shop=%s visitor=%s, dropping event",
                shop, visitor_id,
            )
