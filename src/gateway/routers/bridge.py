"""Bridge routes — merchant takeover control plane, /api/bridge/*.

Merchant app flow:
1. Merchant taps a human-handoff request in their phone app →
   POST /api/bridge/takeover/start  (opens the takeover, AI pauses)
2. Web-chat messages now mirror to the merchant's channel; merchant replies
   arrive via the channel webhook and are injected into the web session.
3. Merchant finishes →
   POST /api/bridge/takeover/end     (AI resumes)

All endpoints are JWT-whitelisted (same as /api/human-handoff).
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.database import get_db
from src.gateway.services import bridge_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/bridge", tags=["bridge"])


class TakeoverStartRequest(BaseModel):
    shop_name: str = Field(..., min_length=1)
    session_id: str = Field(..., min_length=1)
    channel: str = Field(..., min_length=1)              # e.g. "whatsapp"
    channel_recipient_id: str = Field(..., min_length=1)  # merchant's channel id
    ai_paused: bool = True                                # False = monitor-only mode
    summary: str | None = None  # human-handoff summary, forwarded to merchant as intro


class TakeoverEndRequest(BaseModel):
    shop_name: str = Field(..., min_length=1)
    session_id: str = Field(..., min_length=1)


def _normalize_shop_name(shop_name: str) -> str:
    if shop_name.endswith(".myshopify.com"):
        shop_name = shop_name.rsplit(".myshopify.com", 1)[0]
    return shop_name


@router.post("/takeover/start")
async def takeover_start(req: TakeoverStartRequest, db: AsyncSession = Depends(get_db)):
    shop_name = _normalize_shop_name(req.shop_name)
    bridge = await bridge_service.start_takeover(
        db,
        shop_name=shop_name,
        session_id=req.session_id,
        channel=req.channel,
        channel_recipient_id=req.channel_recipient_id,
        ai_paused=req.ai_paused,
        summary=req.summary,
    )
    # Send an intro to the merchant so they know the takeover is live
    intro = (
        f"已接管会话 #{bridge.id}（{req.session_id}）。{req.summary}"
        if req.summary
        else f"已接管会话 #{bridge.id}（{req.session_id}）。"
    )
    await bridge_service.mirror_to_channel(bridge, intro, role="system")
    return {
        "id": bridge.id,
        "shop_name": shop_name,
        "session_id": req.session_id,
        "channel": bridge.channel,
        "channel_recipient_id": bridge.channel_recipient_id,
        "status": bridge.status,
        "ai_paused": bridge.ai_paused,
    }


@router.post("/takeover/end")
async def takeover_end(req: TakeoverEndRequest, db: AsyncSession = Depends(get_db)):
    shop_name = _normalize_shop_name(req.shop_name)
    bridge = await bridge_service.end_takeover(db, shop_name=shop_name, session_id=req.session_id)
    if bridge is None:
        raise HTTPException(status_code=404, detail="No active takeover for this session")
    return {"status": bridge.status, "ai_paused": bridge.ai_paused}


@router.get("/status")
async def takeover_status(
    shop_name: str = Query(...),
    session_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
):
    shop_name = _normalize_shop_name(shop_name)
    bridge = await bridge_service.get_active_bridge(db, shop_name, session_id)
    if bridge is None:
        return {"active": False, "status": "none", "ai_paused": False}
    return {
        "active": True,
        "id": bridge.id,
        "status": bridge.status,
        "ai_paused": bridge.ai_paused,
        "channel": bridge.channel,
        "channel_recipient_id": bridge.channel_recipient_id,
        "created_at": bridge.created_at.isoformat() if bridge.created_at else None,
    }
