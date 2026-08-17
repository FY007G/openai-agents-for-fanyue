"""Event analysis routes — /events/analyze, /events/actions/* endpoints.

The gateway is the single authority for action persistence and execution:
- /events/analyze: persist event stream → call agent → persist action →
  auto-execute low-risk actions (email via SMTP, site message via SSE)
- /actions/pending: list pending-approval actions for a shop
- /actions/{id}/approve|reject: merchant HITL, then execute on approve
- /actions/stream: SSE push of site_message actions to the visitor's browser
- /actions/history: query action history for a customer
"""
import asyncio
import json
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.database import get_db
from src.gateway.external.email_sender import EmailSender
from src.gateway.schemas.event_analysis import (
    ActionApprovalRequest,
    ActionHistoryResponse,
    ActionOut,
    EventAnalyzeRequest,
    EventAnalyzeResponse,
    PendingActionsResponse,
)
from src.gateway.services import action_broadcaster, agent_client, event_analysis_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["event-analysis"])


def _normalize_shop_name(shop_name: str | None) -> str | None:
    """Strip .myshopify.com suffix so shop_name matches the value stored at ingestion."""
    if shop_name and shop_name.endswith(".myshopify.com"):
        shop_name = shop_name.rsplit(".myshopify.com", 1)[0]
    return shop_name


async def _execute_action(record: dict, db: AsyncSession) -> None:
    """Execute an approved action: email via SMTP, site_message via SSE.

    Marks the action as sent after delivery. Site message delivery is
    best-effort: if the visitor is offline (no SSE subscriber), the publish
    is a no-op and the action stays in 'approved' status (not 'sent').
    """
    action_id = record["action_id"]
    action_type = record.get("action_type")
    content = record.get("action_content", {}) or {}
    shop = record.get("shop_name", "")
    # customer_id holds the visitor_id (set by event_buffer from the cookie)
    visitor_id = record.get("customer_id")

    if action_type == "email":
        sender = EmailSender()
        result = await sender.send(
            to=content.get("to", ""),
            subject=content.get("subject", ""),
            body=content.get("body", ""),
        )
        if result["success"]:
            await event_analysis_service.mark_sent(db, action_id)
            logger.info("[execute] Email sent: action_id=%s", action_id)
        else:
            logger.error("[execute] Email failed: action_id=%s error=%s", action_id, result.get("error"))
    elif action_type == "site_message":
        if visitor_id:
            action_broadcaster.publish(shop, visitor_id, {
                "event": "show_card",
                "action_id": action_id,
                "action_type": content.get("message_type", "site_message"),
                "parameters": content,
            })
            await event_analysis_service.mark_sent(db, action_id)
            logger.info("[execute] Site message pushed: action_id=%s shop=%s visitor=%s", action_id, shop, visitor_id)
        else:
            logger.warning("[execute] Site message has no visitor_id, cannot push: action_id=%s", action_id)
    else:
        logger.warning("[execute] Unknown action_type=%s for action_id=%s", action_type, action_id)


@router.post("/analyze", response_model=EventAnalyzeResponse)
async def analyze_events(req: EventAnalyzeRequest, db: AsyncSession = Depends(get_db)):
    """Persist event stream → forward to agents → persist result → auto-execute low-risk → return."""
    if not req.events:
        raise HTTPException(status_code=400, detail="Event stream must contain at least 1 event")

    if req.shop_name.endswith(".myshopify.com"):
        req.shop_name = req.shop_name.removesuffix(".myshopify.com")

    events_data = [e.model_dump() for e in req.events]

    # 1. Persist the event stream
    stream_record = await event_analysis_service.save_event_stream(
        db,
        shop_name=req.shop_name,
        customer_id=req.customer_id,
        customer_email=req.customer_email,
        session_id=req.session_id,
        stream_trigger=req.stream_trigger,
        events=events_data,
    )
    logger.info("[/events/analyze] Stream saved: id=%d shop=%s events=%d", stream_record.id, req.shop_name, len(req.events))

    # 2. Forward to agents
    try:
        agents_resp = await agent_client.post_analyze(req.model_dump())
    except Exception as e:
        logger.error("[/events/analyze] Agents call failed: %s", e)
        await event_analysis_service.update_stream_analysis(
            db, stream_record.id, analysis_summary=f"Agent call failed: {e}", skipped_reason="agent_error", action_id=None,
        )
        raise HTTPException(status_code=502, detail=f"Agents error: {e}")

    # 3. Persist the analysis result
    analysis_summary = agents_resp.get("analysis_summary", "")
    skipped_reason = agents_resp.get("skipped_reason")
    action_data = agents_resp.get("action")
    action_id = None
    action_record = None

    if action_data:
        # Derive status from risk_level: low→approved (auto), high→pending_approval (HITL)
        risk_level = action_data.get("risk_level", "high")
        derived_status = "approved" if risk_level == "low" else "pending_approval"
        action_record = await event_analysis_service.save_action(
            db,
            shop_name=req.shop_name,
            customer_id=req.customer_id,
            customer_email=req.customer_email,
            trigger_event_ids=action_data.get("trigger_events", []),
            trigger_event_types=[e.get("event_type", "") for e in events_data if e.get("event_id") in action_data.get("trigger_events", [])],
            action_type=action_data.get("action_type"),
            action_content=action_data.get("action_content", {}),
            risk_level=risk_level,
            status=derived_status,
        )
        action_id = action_record.action_id

    await event_analysis_service.update_stream_analysis(
        db, stream_record.id, analysis_summary, skipped_reason, action_id,
    )

    # 4. Auto-execute low-risk actions immediately
    if action_record and action_record.status == "approved":
        try:
            await _execute_action(event_analysis_service.action_record_to_dict(action_record), db)
        except Exception as e:
            logger.warning("[/events/analyze] Auto-execute failed (action saved): %s", e)

    # 5. Build response (use gateway's action_id and derived status)
    action_out = None
    if action_data:
        risk_level = action_data.get("risk_level", "high")
        derived_status = "approved" if risk_level == "low" else "pending_approval"
        action_out = ActionOut(
            action_id=action_id or action_data.get("action_id", ""),
            action_type=action_data["action_type"],
            action_content=action_data["action_content"],
            risk_level=risk_level,
            status=derived_status,
            trigger_events=action_data.get("trigger_events", []),
        )

    return EventAnalyzeResponse(
        shop_name=req.shop_name,
        customer_id=req.customer_id,
        analysis_summary=analysis_summary,
        action=action_out,
        skipped_reason=skipped_reason,
    )


@router.get("/actions/pending", response_model=PendingActionsResponse)
async def list_pending_actions(
    shop_name: str = Query(...),
    db: AsyncSession = Depends(get_db),
):
    shop_name = _normalize_shop_name(shop_name)
    actions = await event_analysis_service.get_pending_actions(db, shop_name)
    return PendingActionsResponse(shop_name=shop_name, actions=actions, count=len(actions))


@router.post("/actions/{action_id}/approve")
async def approve_action(action_id: str, req: ActionApprovalRequest, db: AsyncSession = Depends(get_db)):
    """Approve a pending action and execute it locally (no agent forward)."""
    record = await event_analysis_service.approve_action(db, action_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Action not found or not in pending_approval status")

    try:
        await _execute_action(record, db)
    except Exception as e:
        logger.warning("[approve] Execution failed (action already approved in DB): %s", e)

    return {"action_id": action_id, "status": "approved_and_executed", "record": record}


@router.post("/actions/{action_id}/reject")
async def reject_action(action_id: str, req: ActionApprovalRequest, db: AsyncSession = Depends(get_db)):
    """Reject a pending action (local only, no agent forward)."""
    record = await event_analysis_service.reject_action(db, action_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Action not found or not in pending_approval status")
    return {"action_id": action_id, "status": "rejected", "record": record}


@router.get("/actions/history", response_model=ActionHistoryResponse)
async def action_history(
    customer_id: str | None = Query(None),
    customer_email: str | None = Query(None),
    shop_name: str | None = Query(None),
    days: int = Query(7),
    db: AsyncSession = Depends(get_db),
):
    if not customer_id and not customer_email:
        raise HTTPException(status_code=400, detail="Must provide customer_id or customer_email")
    shop_name = _normalize_shop_name(shop_name)
    actions = await event_analysis_service.get_action_history(db, customer_id, customer_email, shop_name, days)
    return ActionHistoryResponse(
        customer_id=customer_id,
        customer_email=customer_email,
        actions=actions,
        count=len(actions),
    )


@router.get("/actions/stream")
async def actions_stream(shop: str = Query(...), visitor_id: str = Query(...)):
    """SSE stream of site_message actions for a specific visitor.

    The frontend subscribes with its cookie visitor_id (which the gateway
    stores as customer_id on the action). Site message actions are pushed
    here in real time when approved/auto-executed.
    """
    shop = _normalize_shop_name(shop)
    q = action_broadcaster.subscribe(shop, visitor_id)

    async def event_generator():
        yield f"data: {json.dumps({'type': 'hello', 'shop': shop, 'visitor_id': visitor_id, 'at': int(time.time() * 1000)})}\n\n"
        try:
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            action_broadcaster.unsubscribe(shop, visitor_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
