"""Pydantic schemas for human-handoff routes."""
from datetime import datetime

from pydantic import BaseModel, Field


class HumanHandoffCreate(BaseModel):
    shop_name: str
    session_id: str
    customer_id: str | None = None
    customer_email: str
    reason: str | None = None
    urgency: str | None = None
    summary: str
    reply_language: str | None = None
    agent_name: str | None = None


class HumanHandoffCreateResponse(BaseModel):
    id: int
    created_at: datetime


class HumanHandoffOut(BaseModel):
    id: int
    session_id: str
    customer_id: str | None = None
    customer_email: str
    reason: str | None = None
    urgency: str | None = None
    summary: str
    reply_language: str | None = None
    agent_name: str | None = None
    created_at: datetime


class HumanHandoffListResponse(BaseModel):
    items: list[HumanHandoffOut] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20
