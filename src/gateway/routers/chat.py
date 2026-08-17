"""Chat routes — SSE forwarding, history, sessions, approve, sync-cart."""
import json
import logging
import time

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.database import get_db
from src.gateway.schemas.chat import (
    ApprovalRequest,
    CartActionRequest,
    CartSyncRequest,
    ChatHistoryResponse,
    ChatMessageOut,
    ChatRequest,
    ChatSessionOut,
    SessionListResponse,
)
from src.gateway.services import agent_client, bridge_service, chat_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])

# Structured card events that the merchant channel cannot render; summarize
# them as a plain-text hint so the merchant knows to look at the web chat.
_CARD_EVENT_LABELS = {
    "product_cards": "商品卡片",
    "discount_card": "折扣卡片",
    "review_card": "评价卡片",
    "bundle_card": "套餐卡片",
    "variant_selector": "规格选择器",
    "checkout_card": "结账卡片",
}


def _normalize_shop_name(shop_name: str) -> str:
    """Strip .myshopify.com suffix so shop_name matches the `shops.name` column."""
    if shop_name.endswith(".myshopify.com"):
        shop_name = shop_name.rsplit(".myshopify.com", 1)[0]
    return shop_name


@router.post("/chat")
async def chat(req: ChatRequest, db: AsyncSession = Depends(get_db)):
    """SSE chat: persist user message, stream from agents, persist events."""
    shop_name = _normalize_shop_name(req.shop_name)
    _gw_t0 = time.perf_counter()
    _persist_total_ms = 0.0
    _persist_count = 0

    async def event_stream():
        # Local counters (shadow outer names so `+=` doesn't hit UnboundLocalError)
        _persist_total_ms = 0.0
        _persist_count = 0
        # Save user message inside the generator so StreamingResponse returns immediately
        t0 = time.perf_counter()
        monitor_on = await bridge_service.get_shop_monitor_enabled(db, shop_name)
        ref_row, session_created = await chat_service.register_conversation(
            db, shop_name, req.session_id, req.customer_id
        )
        # Default low-noise view: notify once per newly opened session with a
        # compact summary instead of streaming the full conversation.
        if session_created and not monitor_on:
            await bridge_service.notify_new_session(
                db, shop_name, ref_row.id, req.customer_id, req.message
            )
        await chat_service.save_user_message(
            db, shop_name, req.session_id, req.message, customer_id=req.customer_id
        )
        logger.info(
            "[perf] sid=%s stage=gw.save_user_message dur_ms=%.1f",
            req.session_id, (time.perf_counter() - t0) * 1000,
        )

        # Merchant takeover: when active with the AI paused, mirror the user
        # message to the merchant's channel and skip the Agent entirely.
        active_bridge = await bridge_service.get_active_bridge(db, shop_name, req.session_id)
        subscribed = await bridge_service.is_session_subscribed(
            db, shop_name, req.session_id
        )
        mirror_live = monitor_on or subscribed
        if active_bridge is not None:
            # Auto-resume the AI after silence on both sides (idle timeout).
            if await bridge_service.expire_idle_takeover(db, shop_name, req.session_id):
                active_bridge = None
                logger.info(
                    "[Bridge] sid=%s idle takeover expired — Agent resumed",
                    req.session_id,
                )
            else:
                # Any user message keeps an active takeover alive.
                await bridge_service.touch_activity(db, active_bridge.id)
        # Live mirror (global monitor or per-session subscription): mirror the
        # user message even without a takeover (takeover sessions are mirrored
        # by the takeover path instead).
        # Live mirror (global monitor or per-session subscription): mirror the
        # user message even without a bound takeover. Pending takeovers
        # (AI still serving, merchant not yet bound) are also covered; only
        # an actually paused takeover mirrors through the takeover path.
        if (active_bridge is None or not active_bridge.ai_paused) and mirror_live:
            await bridge_service.mirror_session_message(
                db, shop_name, req.session_id, req.message, role="user"
            )
        if active_bridge is not None and active_bridge.ai_paused:
            await bridge_service.mirror_to_channel(active_bridge, req.message, role="user")
            logger.info(
                "[Bridge] sid=%s takeover active — user message mirrored, Agent skipped",
                req.session_id,
            )
            # The Agent is not invoked, so no `done` will arrive from it; emit
            # one explicitly or the web frontend stays in its loading state.
            yield "event: done\ndata: {}\n\n"
            return

        first_event_t0 = time.perf_counter()
        _first_event_emitted = False
        _mirror_parts: list[str] = []
        _mirror_full: str | None = None
        _card_counts: dict[str, int] = {}
        async for event_type, data in agent_client.stream_chat(
            message=req.message,
            session_id=req.session_id,
            shop_name=shop_name,
            customer_id=req.customer_id,
            customer_email=req.customer_email,
            language=req.language,
        ):
            # While a merchant is watching, accumulate the AI reply so it can
            # be mirrored to their channel as one message after the stream ends.
            if (active_bridge is not None or mirror_live) and event_type == "text":
                try:
                    token = json.loads(data).get("token")
                    if token:
                        _mirror_parts.append(token)
                except (json.JSONDecodeError, TypeError):
                    pass
            # Prefer the final `message` event's complete text when available —
            # it is more reliable than re-joining token deltas.
            if (active_bridge is not None or mirror_live) and event_type == "message":
                try:
                    msg = json.loads(data)
                    if msg.get("text"):
                        _mirror_full = msg["text"]
                except (json.JSONDecodeError, TypeError):
                    pass
            if (active_bridge is not None or mirror_live) and event_type in _CARD_EVENT_LABELS:
                _card_counts[event_type] = _card_counts.get(event_type, 0) + 1
            if not _first_event_emitted:
                _first_event_emitted = True
                logger.info(
                    "[perf] sid=%s stage=gw.first_event dur_ms=%.1f event=%s",
                    req.session_id, (time.perf_counter() - first_event_t0) * 1000, event_type,
                )
            # Forward to client first, then persist
            yield f"event: {event_type}\ndata: {data}\n\n"
            # Auto-takeover: Agent asked to hand off to a human → open a pending
            # takeover so the merchant can reach in from any channel (no API call).
            if event_type == "human_handoff":
                try:
                    handoff_payload = {}
                    try:
                        handoff_payload = json.loads(data) if data else {}
                    except (json.JSONDecodeError, TypeError):
                        pass
                    await bridge_service.auto_start_from_handoff(
                        db,
                        shop_name,
                        req.session_id,
                        summary=handoff_payload.get("summary"),
                        # Email preferred as the merchant-facing identity; fall
                        # back to the handoff payload's customer_id if present.
                        customer_id=req.customer_email
                        or handoff_payload.get("customer_id"),
                    )
                except Exception:
                    logger.exception(
                        "[Bridge] auto_start_from_handoff failed: session=%s",
                        req.session_id,
                    )
            if event_type in chat_service.PERSIST_EVENTS:
                pt0 = time.perf_counter()
                await chat_service.save_event_message(
                    db, shop_name, req.session_id, event_type, data,
                )
                _persist_total_ms += (time.perf_counter() - pt0) * 1000
                _persist_count += 1

        # Mirror the complete AI reply to the merchant's channel (if watching).
        if active_bridge is not None and active_bridge.ai_paused:
            mirror_text = _mirror_full or "".join(_mirror_parts)
            if mirror_text:
                await bridge_service.mirror_to_channel(
                    active_bridge, mirror_text, role="assistant"
                )
            if _card_counts:
                card_summary = "、".join(
                    f"{_CARD_EVENT_LABELS.get(ev, ev)}×{n}"
                    for ev, n in _card_counts.items()
                )
                await bridge_service.mirror_to_channel(
                    active_bridge, f"[网页端另有: {card_summary}]", role="assistant"
                )
        elif mirror_live:
            # Live mirror (monitor/subscribed): push the AI reply to the
            # merchant channels.
            mirror_text = _mirror_full or "".join(_mirror_parts)
            if mirror_text:
                await bridge_service.mirror_session_message(
                    db, shop_name, req.session_id, mirror_text, role="assistant"
                )

        logger.info(
            "[perf] sid=%s stage=gw.persist_events total_ms=%.1f count=%d gw_total_ms=%.1f",
            req.session_id, _persist_total_ms, _persist_count,
            (time.perf_counter() - _gw_t0) * 1000,
        )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/chat/history", response_model=ChatHistoryResponse)
async def chat_history(
    session_id: str = Query(...),
    shop_name: str = Query(...),
    limit: int = Query(50),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db),
):
    shop_name = _normalize_shop_name(shop_name)
    messages = await chat_service.get_chat_history(db, shop_name, session_id, limit, offset)
    return ChatHistoryResponse(
        session_id=session_id,
        messages=[ChatMessageOut(
            id=m.id,
            role=m.role,
            content=m.content,
            agent_name=m.agent_name,
            tool_name=m.tool_name,
            created_at=m.created_at,
        ) for m in messages],
    )


@router.post("/chat/approve")
async def chat_approve(req: ApprovalRequest, db: AsyncSession = Depends(get_db)):
    payload = req.model_dump()
    payload["shop_name"] = _normalize_shop_name(req.shop_name)
    resp = await agent_client.post_to_agents("/chat/approve", payload)
    return {"status": resp.status_code, "response": resp.json() if resp.status_code == 200 else resp.text}


@router.post("/chat/sync-cart")
async def chat_sync_cart(req: CartSyncRequest, db: AsyncSession = Depends(get_db)):
    payload = req.model_dump()
    payload["shop_name"] = _normalize_shop_name(req.shop_name)
    resp = await agent_client.post_to_agents("/chat/sync-cart", payload)
    return {"status": resp.status_code, "response": resp.json() if resp.status_code == 200 else resp.text}


@router.post("/chat/cart")
async def chat_cart(req: CartActionRequest, db: AsyncSession = Depends(get_db)):
    payload = req.model_dump()
    payload["shop_name"] = _normalize_shop_name(req.shop_name)
    resp = await agent_client.post_to_agents("/chat/cart", payload)
    if resp.status_code == 200:
        return resp.json()
    return {"error": f"Agents returned {resp.status_code}", "detail": resp.text[:200]}


@router.get("/chat/sessions", response_model=SessionListResponse)
async def chat_sessions(
    shop_name: str = Query(...),
    limit: int = Query(50),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db),
):
    shop_name = _normalize_shop_name(shop_name)
    sessions = await chat_service.get_chat_sessions(db, shop_name, limit, offset)
    return SessionListResponse(
        sessions=[ChatSessionOut(**s) for s in sessions],
    )


@router.get("/chat/sessions/{session_id}/messages", response_model=ChatHistoryResponse)
async def chat_session_messages(
    session_id: str,
    shop_name: str = Query(...),
    limit: int = Query(50),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db),
):
    shop_name = _normalize_shop_name(shop_name)
    messages = await chat_service.get_session_messages(db, shop_name, session_id, limit, offset)
    return ChatHistoryResponse(
        session_id=session_id,
        messages=[ChatMessageOut(
            id=m.id,
            role=m.role,
            content=m.content,
            agent_name=m.agent_name,
            tool_name=m.tool_name,
            created_at=m.created_at,
        ) for m in messages],
    )
