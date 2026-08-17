"""Tracking service — single event ingestion pipeline.

1. Find or create VisitorSession
2. Create BehaviorEvent
3. Update session last_active_at
4. Upsert MetricHourly
5. Broadcast to SSE subscribers
6. Buffer trigger state for batch analysis via /events/analyze
"""
import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.models.tracking import BehaviorEvent, VisitorSession
from src.gateway.schemas.tracking import EventTrackRequest
from src.gateway.services import metrics_broadcaster, metrics_service
from src.gateway.services.event_buffer import buffer_manager

logger = logging.getLogger(__name__)


async def ingest_event(db: AsyncSession, req: EventTrackRequest) -> dict:
    session = await _find_or_create_session(
        db,
        shop=req.shop,
        visitor_id=req.visitor_id,
        session_id=req.session_id,
        user_agent=req.user_agent,
        referrer=req.referrer,
        page_url=req.page_url,
    )

    event = BehaviorEvent(
        id=str(uuid.uuid4()),
        shop=req.shop,
        session_id=session.id,
        event_type=req.event_type,
        source=req.source,
        product_id=req.product_id,
        product_title=req.product_title,
        variant_id=req.variant_id,
        query=req.query,
        cart_token=req.cart_token,
        order_id=req.order_id,
        value=req.value,
        currency=req.currency,
        page_url=req.page_url,
        page_title=req.page_title,
        event_metadata=json.dumps(req.metadata) if req.metadata else None,
    )
    db.add(event)

    # Update session last_active_at
    stmt = (
        update(VisitorSession)
        .where(VisitorSession.id == session.id)
        .values(last_active_at=datetime.now(timezone.utc))
    )
    await db.execute(stmt)

    # Metric aggregation (auto_commit=False → flush only, commit happens below)
    occurred_at = None
    if req.occurred_at:
        try:
            occurred_at = datetime.fromtimestamp(req.occurred_at / 1000, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            occurred_at = None

    await metrics_service.upsert_metric(
        db,
        shop=req.shop,
        event_type=req.event_type,
        value=req.value,
        currency=req.currency,
        occurred_at=occurred_at,
        source=req.source,
        auto_commit=False,
    )

    # Single atomic commit for event + session update + metric upsert
    await db.commit()
    await db.refresh(event)

    # Broadcast to SSE subscribers
    metrics_broadcaster.publish(req.shop, {
        "eventType": req.event_type,
        "value": req.value,
        "currency": req.currency,
        "occurredAt": int(datetime.now(timezone.utc).timestamp() * 1000),
    })

    # Buffer trigger state for batch analysis via /events/analyze
    decision = await buffer_manager.add_event(
        shop=req.shop,
        session_id=session.id,
        visitor_id=req.visitor_id,
        raw_event_type=req.event_type,
    )
    if decision.flush:
        asyncio.create_task(buffer_manager.flush_buffer(decision.key, decision.trigger))

    return {"success": True, "event_id": event.id, "session_id": session.id}


async def _find_or_create_session(
    db: AsyncSession,
    shop: str,
    visitor_id: str | None,
    session_id: str | None,
    user_agent: str | None,
    referrer: str | None,
    page_url: str | None,
) -> VisitorSession:
    # Step 1: Try by session_id
    if session_id:
        stmt = select(VisitorSession).where(VisitorSession.id == session_id)
        result = await db.execute(stmt)
        existing = result.scalar_one_or_none()
        if existing:
            return existing

    # Step 2: Try by visitor_id + shop
    if visitor_id:
        stmt = (
            select(VisitorSession)
            .where(VisitorSession.shop == shop, VisitorSession.visitor_id == visitor_id)
            .order_by(VisitorSession.last_active_at.desc())
            .limit(1)
        )
        result = await db.execute(stmt)
        existing = result.scalar_one_or_none()
        if existing:
            return existing

    # Step 3: Create new session
    effective_visitor_id = visitor_id or f"anon_{int(datetime.now(timezone.utc).timestamp())}_{uuid.uuid4().hex[:8]}"
    session = VisitorSession(
        id=str(uuid.uuid4()),
        shop=shop,
        visitor_id=effective_visitor_id,
        user_agent=user_agent,
        referrer=referrer,
        landing_page=page_url,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


