"""Pydantic schemas for event analysis routes."""
from typing import Any, Literal

from pydantic import BaseModel, Field


class ConsumerEventIn(BaseModel):
    event_id: str
    event_type: str
    timestamp: str
    payload: dict[str, Any] = Field(default_factory=dict)


class EventAnalyzeRequest(BaseModel):
    shop_name: str
    customer_id: str | None = None
    customer_email: str | None = None
    session_id: str | None = None
    events: list[ConsumerEventIn]
    stream_trigger: str | None = None


class ActionOut(BaseModel):
    action_id: str
    action_type: Literal["email", "site_message"]
    action_content: dict[str, Any]
    risk_level: Literal["low", "high"]
    status: Literal["approved", "pending_approval"]
    trigger_events: list[str]


class EventAnalyzeResponse(BaseModel):
    shop_name: str
    customer_id: str | None = None
    analysis_summary: str
    action: ActionOut | None = None
    skipped_reason: str | None = None


class ActionApprovalRequest(BaseModel):
    shop_name: str
    decision: Literal["approve", "reject"]


class PendingActionsResponse(BaseModel):
    shop_name: str
    actions: list[dict[str, Any]] = Field(default_factory=list)
    count: int = 0


class ActionHistoryResponse(BaseModel):
    customer_id: str | None = None
    customer_email: str | None = None
    actions: list[dict[str, Any]] = Field(default_factory=list)
    count: int = 0
