"""Event analysis service — persistence for event streams and action logs."""
import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.models.event_analysis import ActionLogRecord, EventStreamRecord

logger = logging.getLogger(__name__)


async def save_event_stream(
    db: AsyncSession,
    shop_name: str,
    customer_id: str | None,
    customer_email: str | None,
    session_id: str | None,
    stream_trigger: str | None,
    events: list[dict],
) -> EventStreamRecord:
    record = EventStreamRecord(
        shop_name=shop_name,
        customer_id=customer_id,
        customer_email=customer_email,
        session_id=session_id,
        stream_trigger=stream_trigger,
        events_json=json.dumps(events, ensure_ascii=False),
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    return record


async def update_stream_analysis(
    db: AsyncSession,
    stream_id: int,
    analysis_summary: str,
    skipped_reason: str | None,
    action_id: str | None,
) -> None:
    stmt = (
        update(EventStreamRecord)
        .where(EventStreamRecord.id == stream_id)
        .values(
            analysis_summary=analysis_summary,
            skipped_reason=skipped_reason,
            action_id=action_id,
        )
    )
    await db.execute(stmt)
    await db.commit()


async def save_action(
    db: AsyncSession,
    shop_name: str,
    customer_id: str | None,
    customer_email: str | None,
    trigger_event_ids: list[str],
    trigger_event_types: list[str],
    action_type: str,
    action_content: dict,
    risk_level: str,
    status: str = "pending_approval",
) -> ActionLogRecord:
    action_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    record = ActionLogRecord(
        action_id=action_id,
        shop_name=shop_name,
        customer_id=customer_id,
        customer_email=customer_email,
        trigger_event_ids=json.dumps(trigger_event_ids),
        trigger_event_types=json.dumps(trigger_event_types),
        action_type=action_type,
        action_content=json.dumps(action_content, ensure_ascii=False),
        risk_level=risk_level,
        status=status,
        created_at=now,
    )
    db.add(record)
    await db.commit()
    return record


def action_record_to_dict(record: ActionLogRecord) -> dict:
    d = {
        "action_id": record.action_id,
        "shop_name": record.shop_name,
        "customer_id": record.customer_id,
        "customer_email": record.customer_email,
        "trigger_event_ids": _json_parse(record.trigger_event_ids),
        "trigger_event_types": _json_parse(record.trigger_event_types),
        "action_type": record.action_type,
        "action_content": _json_parse(record.action_content),
        "risk_level": record.risk_level,
        "status": record.status,
        "created_at": record.created_at,
        "approved_at": record.approved_at,
        "sent_at": record.sent_at,
    }
    return d


async def get_pending_actions(
    db: AsyncSession,
    shop_name: str,
) -> list[dict]:
    stmt = (
        select(ActionLogRecord)
        .where(ActionLogRecord.shop_name == shop_name, ActionLogRecord.status == "pending_approval")
        .order_by(ActionLogRecord.created_at.desc())
    )
    result = await db.execute(stmt)
    return [action_record_to_dict(r) for r in result.scalars().all()]


async def approve_action(db: AsyncSession, action_id: str) -> dict | None:
    now = datetime.now(timezone.utc).isoformat()
    stmt = (
        update(ActionLogRecord)
        .where(ActionLogRecord.action_id == action_id, ActionLogRecord.status == "pending_approval")
        .values(status="approved", approved_at=now)
    )
    result = await db.execute(stmt)
    await db.commit()
    if result.rowcount == 0:
        return None
    stmt2 = select(ActionLogRecord).where(ActionLogRecord.action_id == action_id)
    row = (await db.execute(stmt2)).scalar_one_or_none()
    return action_record_to_dict(row) if row else None


async def reject_action(db: AsyncSession, action_id: str) -> dict | None:
    stmt = (
        update(ActionLogRecord)
        .where(ActionLogRecord.action_id == action_id, ActionLogRecord.status == "pending_approval")
        .values(status="rejected")
    )
    result = await db.execute(stmt)
    await db.commit()
    if result.rowcount == 0:
        return None
    stmt2 = select(ActionLogRecord).where(ActionLogRecord.action_id == action_id)
    row = (await db.execute(stmt2)).scalar_one_or_none()
    return action_record_to_dict(row) if row else None


async def mark_sent(db: AsyncSession, action_id: str) -> dict | None:
    """Mark an approved action as sent (delivery completed).

    Used after the gateway delivers the action (email sent via SMTP, or
    site message pushed via SSE).
    """
    now = datetime.now(timezone.utc).isoformat()
    stmt = (
        update(ActionLogRecord)
        .where(ActionLogRecord.action_id == action_id, ActionLogRecord.status == "approved")
        .values(status="sent", sent_at=now)
    )
    result = await db.execute(stmt)
    await db.commit()
    if result.rowcount == 0:
        return None
    stmt2 = select(ActionLogRecord).where(ActionLogRecord.action_id == action_id)
    row = (await db.execute(stmt2)).scalar_one_or_none()
    return action_record_to_dict(row) if row else None


async def get_action_history(
    db: AsyncSession,
    customer_id: str | None = None,
    customer_email: str | None = None,
    shop_name: str | None = None,
    days: int = 7,
) -> list[dict]:
    customer_key = customer_id or customer_email
    if not customer_key:
        return []
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    stmt = (
        select(ActionLogRecord)
        .where(
            (ActionLogRecord.customer_id == customer_key) | (ActionLogRecord.customer_email == customer_key),
            ActionLogRecord.created_at >= cutoff,
        )
        .order_by(ActionLogRecord.created_at.desc())
    )
    if shop_name:
        stmt = stmt.where(ActionLogRecord.shop_name == shop_name)
    result = await db.execute(stmt)
    return [action_record_to_dict(r) for r in result.scalars().all()]


def _json_parse(val: str | None):
    if not val:
        return val
    try:
        return json.loads(val)
    except (json.JSONDecodeError, TypeError):
        return val
