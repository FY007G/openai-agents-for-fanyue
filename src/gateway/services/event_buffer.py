"""Event buffer — trigger-state tracking + DB query flush.

Memory only holds lightweight trigger state (shop, session_id, event_count, timer).
On flush, query BehaviorEvent rows from DB, build ConsumerEventIn list,
and call Gateway's own /api/events/analyze handler for full persistence chain.

Flush triggers (in priority order):
1. High-intent event (add_to_cart, checkout_start, purchase) → immediate
2. Count threshold (5 events) → flush on add
3. Timeout (30s since first event in buffer) → background timer
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select, update

from src.gateway.database import async_session
from src.gateway.models.tracking import BehaviorEvent, VisitorSession
from src.gateway.routers.event import analyze_events
from src.gateway.schemas.event_analysis import ConsumerEventIn, EventAnalyzeRequest

logger = logging.getLogger(__name__)

_HIGH_INTENT_TYPES = {"add_to_cart", "checkout_start", "purchase"}
_FLUSH_COUNT_THRESHOLD = 5
_FLUSH_TIMEOUT_SECONDS = 30

# Pixel event_type → agents event_type
_EVENT_TYPE_MAP = {
    "page_view": "Visitor Enter Store",
    "product_view": "View Product",
    "add_to_cart": "Add to Cart",
    "remove_from_cart": "Remove From Cart",
    "checkout_start": "Initiate Checkout",
    "purchase": "Payment Completed",
    "search": "Search Product",
    "view_category": "View Category",
    "variant_select": "Selecting Variant",
    "pdp_dwell_15s": "PDP Dwell Time 15s",
    "pdp_dwell_30s": "PDP Dwell Time 30s",
}


@dataclass
class FlushDecision:
    flush: bool
    key: str = ""
    trigger: str = ""


@dataclass
class SessionTriggerState:
    shop: str
    session_id: str
    visitor_id: str | None
    event_count: int = 0
    created_at: float = field(default_factory=time.monotonic)
    flush_handle: asyncio.Task | None = None


class EventBufferManager:
    def __init__(self) -> None:
        self._states: dict[str, SessionTriggerState] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _key(shop: str, session_id: str) -> str:
        return f"{shop}::{session_id}"

    async def add_event(
        self,
        shop: str,
        session_id: str,
        visitor_id: str | None,
        raw_event_type: str,
    ) -> FlushDecision:
        key = self._key(shop, session_id)

        async with self._lock:
            state = self._states.get(key)
            if state is None:
                state = SessionTriggerState(
                    shop=shop,
                    session_id=session_id,
                    visitor_id=visitor_id,
                )
                self._states[key] = state
                state.flush_handle = asyncio.create_task(
                    self._timeout_flush(key, _FLUSH_TIMEOUT_SECONDS)
                )

            state.event_count += 1

            if raw_event_type in _HIGH_INTENT_TYPES:
                if state.flush_handle:
                    state.flush_handle.cancel()
                    state.flush_handle = None
                return FlushDecision(flush=True, key=key, trigger="high_intent")

            if state.event_count >= _FLUSH_COUNT_THRESHOLD:
                if state.flush_handle:
                    state.flush_handle.cancel()
                    state.flush_handle = None
                return FlushDecision(flush=True, key=key, trigger="count_threshold")

            return FlushDecision(flush=False)

    async def flush_buffer(self, key: str, trigger: str) -> None:
        state = None
        async with self._lock:
            state = self._states.pop(key, None)
            if state is None:
                return
            if state.flush_handle:
                state.flush_handle.cancel()
                state.flush_handle = None

        await _analyze_session(state, trigger)

    async def _timeout_flush(self, key: str, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        await self.flush_buffer(key, trigger="timeout")

    async def flush_all(self) -> None:
        async with self._lock:
            items = list(self._states.items())
            self._states.clear()

        for key, state in items:
            if state.flush_handle:
                state.flush_handle.cancel()
            await _analyze_session(state, trigger="shutdown")


async def _analyze_session(state: SessionTriggerState, trigger: str) -> None:
    """Query unanalyzed events from DB, build stream, call Gateway's /api/events/analyze."""
    try:
        async with async_session() as db:
            # 1. Query unanalyzed events
            stmt = (
                select(BehaviorEvent)
                .where(
                    BehaviorEvent.session_id == state.session_id,
                    BehaviorEvent.analyzed_at.is_(None),
                )
                .order_by(BehaviorEvent.created_at.asc())
            )
            result = await db.execute(stmt)
            events = result.scalars().all()

            if not events:
                logger.info(
                    "[EventBuffer] No unanalyzed events for session=%s, skipping",
                    state.session_id,
                )
                return

            # 2. Get visitor_id from VisitorSession (if not already known)
            visitor_id = state.visitor_id
            if not visitor_id:
                vs_stmt = select(VisitorSession.visitor_id).where(
                    VisitorSession.id == state.session_id
                )
                vs_result = await db.execute(vs_stmt)
                row = vs_result.scalar_one_or_none()
                visitor_id = row if row else None

            # 3. Build ConsumerEventIn list
            consumer_events = [_build_consumer_event(e) for e in events]

            # 4. Build request and call Gateway's own /api/events/analyze handler
            req = EventAnalyzeRequest(
                shop_name=state.shop,
                customer_id=visitor_id,
                session_id=state.session_id,
                events=consumer_events,
                stream_trigger=trigger,
            )

            await analyze_events(req, db)

            # 5. Mark events as analyzed
            event_ids = [e.id for e in events]
            now = datetime.now(timezone.utc)
            stmt_update = (
                update(BehaviorEvent)
                .where(BehaviorEvent.id.in_(event_ids))
                .values(analyzed_at=now)
            )
            await db.execute(stmt_update)
            await db.commit()

            logger.info(
                "[EventBuffer] Analyzed session=%s events=%d trigger=%s",
                state.session_id,
                len(events),
                trigger,
            )
    except Exception as e:
        logger.warning(
            "[EventBuffer] Analyze failed session=%s trigger=%s: %s",
            state.session_id,
            trigger,
            e,
        )


def _build_consumer_event(event: BehaviorEvent) -> ConsumerEventIn:
    """Convert a BehaviorEvent row to ConsumerEventIn for /events/analyze."""
    payload = {
        "product_id": event.product_id,
        "variant_id": event.variant_id,
        "query": event.query,
        "order_id": event.order_id,
        "value": event.value,
        "page_url": event.page_url,
        "source": event.source,
    }

    # Parse dwell_seconds from event_metadata JSON
    if event.event_metadata:
        try:
            meta = json.loads(event.event_metadata)
            payload["dwell_seconds"] = meta.get("dwellSeconds")
        except (json.JSONDecodeError, TypeError):
            pass

    return ConsumerEventIn(
        event_id=event.id,
        event_type=_EVENT_TYPE_MAP.get(event.event_type, event.event_type),
        timestamp=event.created_at.isoformat(),
        payload=payload,
    )


buffer_manager = EventBufferManager()
