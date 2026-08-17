"""Human-handoff routes — /api/human-handoff POST (落盘) + GET (查询).

Frontend flow:
- AI emits `human_handoff` SSE event → frontend pops a card to collect email
- Consumer confirms → frontend POSTs here to persist the handoff record
- Merchant admin queries GET to view all handoff messages for their shop

Both endpoints are JWT-whitelisted (no auth) — same as /api/chat.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.database import get_db
from src.gateway.schemas.human_handoff import (
    HumanHandoffCreate,
    HumanHandoffCreateResponse,
    HumanHandoffListResponse,
    HumanHandoffOut,
)
from src.gateway.services import human_handoff_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["human-handoff"])


def _normalize_shop_name(shop_name: str | None) -> str | None:
    if shop_name and shop_name.endswith(".myshopify.com"):
        shop_name = shop_name.rsplit(".myshopify.com", 1)[0]
    return shop_name


@router.post("/human-handoff", response_model=HumanHandoffCreateResponse)
async def create_handoff(req: HumanHandoffCreate, db: AsyncSession = Depends(get_db)):
    req.shop_name = _normalize_shop_name(req.shop_name) or ""
    if not req.shop_name:
        raise HTTPException(status_code=422, detail="shop_name must not be empty")
    record = await human_handoff_service.save_handoff(
        db,
        shop_name=req.shop_name,
        session_id=req.session_id,
        customer_id=req.customer_id,
        customer_email=req.customer_email,
        reason=req.reason,
        urgency=req.urgency,
        summary=req.summary,
        reply_language=req.reply_language,
        agent_name=req.agent_name,
    )
    return HumanHandoffCreateResponse(id=record.id, created_at=record.created_at)


@router.get("/human-handoff", response_model=HumanHandoffListResponse)
async def list_handoffs(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    shop = _normalize_shop_name(shop) or ""
    if not shop:
        raise HTTPException(status_code=422, detail="shop must not be empty")
    data = await human_handoff_service.list_handoffs(
        db, shop=shop, days=days, page=page, page_size=page_size, session_id=session_id,
    )
    items = [HumanHandoffOut(
        id=r.id,
        session_id=r.session_id,
        customer_id=r.customer_id,
        customer_email=r.customer_email,
        reason=r.reason,
        urgency=r.urgency,
        summary=r.summary,
        reply_language=r.reply_language,
        agent_name=r.agent_name,
        created_at=r.created_at,
    ) for r in data["items"]]
    return HumanHandoffListResponse(
        items=items,
        total=data["total"],
        page=data["page"],
        page_size=data["page_size"],
    )
