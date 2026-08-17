"""Persistence service for human-handoff records."""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.models.human_handoff import HumanHandoffRecord

logger = logging.getLogger(__name__)


async def save_handoff(
    db: AsyncSession,
    *,
    shop_name: str,
    session_id: str,
    customer_email: str,
    summary: str,
    customer_id: str | None = None,
    reason: str | None = None,
    urgency: str | None = None,
    reply_language: str | None = None,
    agent_name: str | None = None,
) -> HumanHandoffRecord:
    record = HumanHandoffRecord(
        shop_name=shop_name,
        session_id=session_id,
        customer_id=customer_id,
        customer_email=customer_email,
        reason=reason,
        urgency=urgency,
        summary=summary,
        reply_language=reply_language,
        agent_name=agent_name,
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    logger.info("[human_handoff] saved id=%s shop=%s session=%s", record.id, shop_name, session_id)
    return record


async def list_handoffs(
    db: AsyncSession,
    shop: str,
    days: int = 7,
    page: int = 1,
    page_size: int = 20,
    session_id: str | None = None,
) -> dict:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    base = select(HumanHandoffRecord).where(
        HumanHandoffRecord.shop_name == shop,
        HumanHandoffRecord.created_at >= cutoff,
    )
    if session_id:
        base = base.where(HumanHandoffRecord.session_id == session_id)

    total = (await db.execute(
        select(func.count()).select_from(base.subquery())
    )).scalar_one()

    offset = (page - 1) * page_size
    rows = (await db.execute(
        base.order_by(HumanHandoffRecord.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )).scalars().all()

    return {
        "items": list(rows),
        "total": total,
        "page": page,
        "page_size": page_size,
    }
