"""Pydantic schemas for behavior tracking / metrics endpoints."""
from typing import Any

from pydantic import BaseModel, Field


class EventTrackRequest(BaseModel):
    shop: str
    visitor_id: str | None = None
    session_id: str | None = None
    event_type: str
    source: str = "pixel"  # "pixel" | "webhook"
    product_id: str | None = None
    product_title: str | None = None
    variant_id: str | None = None
    query: str | None = None
    cart_token: str | None = None
    order_id: str | None = None
    value: float | None = None
    currency: str | None = None
    page_url: str | None = None
    page_title: str | None = None
    metadata: dict[str, Any] | None = None
    user_agent: str | None = None
    referrer: str | None = None
    occurred_at: float | None = None  # epoch ms from pixel


class EventTrackResponse(BaseModel):
    success: bool = True
    event_id: str
    session_id: str


class MetricHourlyOut(BaseModel):
    hour_bucket: str  # ISO 8601
    event_type: str
    count: int
    sum_value: float
    currency: str


class MetricsHourlyResponse(BaseModel):
    rows: list[MetricHourlyOut] = Field(default_factory=list)


class DashboardBucketOut(BaseModel):
    label: str
    counts: dict[str, int] = Field(default_factory=dict)


class DashboardTotalsOut(BaseModel):
    count: int
    sum_value: float
    currency: str = ""


class MetricsDashboardResponse(BaseModel):
    shop: str
    days: int
    totals: dict[str, DashboardTotalsOut] = Field(default_factory=dict)
    trend: list[DashboardBucketOut] = Field(default_factory=list)


class PixelActivateRequest(BaseModel):
    shop_name: str
    app_url: str


class PixelActivateResponse(BaseModel):
    status: str  # "unchanged" | "created" | "updated" | "error"
    pixel_id: str | None = None
    api_endpoint: str | None = None
    message: str | None = None


class FeedbackRequest(BaseModel):
    uid: str | None = None
    session_id: str | None = None
    shop_id: str
    action_id: str | None = None
    feedback_type: str
    detail: str | None = None


class FeedbackResponse(BaseModel):
    success: bool = True
