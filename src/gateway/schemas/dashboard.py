"""Pydantic schemas for dashboard API endpoints."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

# ── Behavior Signals ──────────────────────────────────────────────

class BehaviorSignalOut(BaseModel):
    active_visitors: int = 0
    product_views: int = 0
    add_to_cart_count: int = 0
    cart_abandoned: int = 0
    checkout_abandoned: int = 0
    searches: int = 0
    zero_result_searches: int = 0
    visitor_compare_rate: float = 0.0
    product_view_compare_rate: float = 0.0
    add_to_cart_compare_rate: float = 0.0


class BehaviorInsightOut(BaseModel):
    pattern: str
    count: int = 0
    description: str


class BehaviorSignalsResponse(BaseModel):
    signals: BehaviorSignalOut
    insights: list[BehaviorInsightOut] = Field(default_factory=list)


# ── AI Decisions ─────────────────────────────────────────────────

class DecisionActionOut(BaseModel):
    action_id: str
    action_type: str
    action_content: dict[str, Any]
    risk_level: str
    status: str


class AiDecisionOut(BaseModel):
    stream_id: int
    created_at: datetime
    stream_trigger: str | None = None
    analysis_summary: str | None = None
    skipped_reason: str | None = None
    action: DecisionActionOut | None = None


class AiDecisionsResponse(BaseModel):
    decisions: list[AiDecisionOut] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


# ── Sales Value ──────────────────────────────────────────────────

class SalesValueOut(BaseModel):
    total_actions: int = 0
    emails_sent: int = 0
    site_messages_sent: int = 0
    pending_approval: int = 0
    approved: int = 0
    rejected: int = 0
    attributed_revenue: float = 0.0
    conversion_rate: float = 0.0


class DailyActionOut(BaseModel):
    date: str  # YYYY-MM-DD
    emails: int = 0
    site_messages: int = 0
    sent: int = 0
    converted: int = 0


class SalesValueResponse(BaseModel):
    summary: SalesValueOut
    daily_breakdown: list[DailyActionOut] = Field(default_factory=list)


# ── Outreach Actions ─────────────────────────────────────────────

class OutreachActionOut(BaseModel):
    action_id: str
    action_type: str
    action_content: dict[str, Any]
    risk_level: str
    status: str
    customer_email: str | None = None
    trigger_event_types: list[str] = Field(default_factory=list)
    created_at: datetime
    approved_at: datetime | None = None
    sent_at: datetime | None = None


class OutreachActionsResponse(BaseModel):
    actions: list[OutreachActionOut] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


# ── Service Value ────────────────────────────────────────────────

class ServiceValueOut(BaseModel):
    total_sessions: int = 0
    total_messages: int = 0
    ai_messages: int = 0
    user_messages: int = 0
    handoffs: int = 0
    tool_calls: int = 0
    self_service_rate: float = 0.0
    total_sessions_compare_rate: float = 0.0
    total_messages_compare_rate: float = 0.0
    handoffs_compare_rate: float = 0.0
    self_service_rate_compare_rate: float = 0.0
    compare_period: str = "相比上周"


class ToolUsageOut(BaseModel):
    tool_name: str
    count: int


class DailyServiceOut(BaseModel):
    date: str  # YYYY-MM-DD
    sessions: int = 0
    messages: int = 0
    handoffs: int = 0


class ServiceValueResponse(BaseModel):
    summary: ServiceValueOut
    tool_breakdown: list[ToolUsageOut] = Field(default_factory=list)
    daily_breakdown: list[DailyServiceOut] = Field(default_factory=list)


# ── Conversion Funnel ────────────────────────────────────────────

class FunnelStageOut(BaseModel):
    stage_name: str
    stage_order: int
    user_count: int = 0
    conversion_rate: float = 0.0


class ConversionFunnelResponse(BaseModel):
    stages: list[FunnelStageOut] = Field(default_factory=list)


# ── Product Cards Stats ──────────────────────────────────────────

class TopProductOut(BaseModel):
    product_title: str
    product_id: str | None = None
    count: int


class ProductCardsStatsResponse(BaseModel):
    total_cards_shown: int = 0
    top_products: list[TopProductOut] = Field(default_factory=list)


# ── Product Card Impressions (per customer) ──────────────────────

class ProductCardImpressionOut(BaseModel):
    customer_id: str
    card_impression_count: int = 0
    last_shown_at: datetime | None = None


class ProductCardImpressionsResponse(BaseModel):
    items: list[ProductCardImpressionOut] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20
