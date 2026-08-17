"""Dashboard routes — /dashboard/* aggregation endpoints for management UI."""
import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.database import get_db
from src.gateway.schemas.dashboard import (
    AiDecisionsResponse,
    BehaviorSignalsResponse,
    ConversionFunnelResponse,
    OutreachActionsResponse,
    ProductCardImpressionsResponse,
    ProductCardsStatsResponse,
    SalesValueResponse,
    ServiceValueResponse,
)
from src.gateway.services import dashboard_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["dashboard"])


def _normalize_shop_name(shop_name: str) -> str:
    """Strip .myshopify.com suffix so shop_name matches the value stored at ingestion."""
    if shop_name.endswith(".myshopify.com"):
        shop_name = shop_name.rsplit(".myshopify.com", 1)[0]
    return shop_name


@router.get("/behavior-signals", response_model=BehaviorSignalsResponse)
async def behavior_signals(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
):
    data = await dashboard_service.get_behavior_signals(db, _normalize_shop_name(shop), days)
    return BehaviorSignalsResponse(**data)


@router.get("/ai-decisions", response_model=AiDecisionsResponse)
async def ai_decisions(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    data = await dashboard_service.get_ai_decisions(db, _normalize_shop_name(shop), days, page, page_size)
    return AiDecisionsResponse(**data)


@router.get("/sales-value", response_model=SalesValueResponse)
async def sales_value(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
):
    data = await dashboard_service.get_sales_value(db, _normalize_shop_name(shop), days)
    return SalesValueResponse(**data)


@router.get("/outreach-actions", response_model=OutreachActionsResponse)
async def outreach_actions(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    action_type: str | None = Query(None),
    status: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    data = await dashboard_service.get_outreach_actions(
        db, _normalize_shop_name(shop), days, action_type, status, page, page_size,
    )
    return OutreachActionsResponse(**data)


@router.get("/service-value", response_model=ServiceValueResponse)
async def service_value(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
):
    data = await dashboard_service.get_service_value(db, _normalize_shop_name(shop), days)
    return ServiceValueResponse(**data)


@router.get("/product-cards-stats", response_model=ProductCardsStatsResponse)
async def product_cards_stats(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
):
    return await dashboard_service.get_product_cards_stats(db, _normalize_shop_name(shop), days)


@router.get("/conversion-funnel", response_model=ConversionFunnelResponse)
async def conversion_funnel(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
):
    data = await dashboard_service.get_conversion_funnel(db, _normalize_shop_name(shop), days)
    return ConversionFunnelResponse(**data)


@router.get("/product-card-impressions", response_model=ProductCardImpressionsResponse)
async def product_card_impressions(
    shop: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    data = await dashboard_service.get_product_card_impressions(
        db, _normalize_shop_name(shop), days, page, page_size,
    )
    return ProductCardImpressionsResponse(**data)
