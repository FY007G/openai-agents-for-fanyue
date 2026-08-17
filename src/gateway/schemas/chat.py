"""Pydantic schemas for chat routes."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str
    session_id: str
    shop_name: str
    customer_id: str | None = None
    customer_email: str | None = None
    language: str = "en"


class ChatMessageOut(BaseModel):
    id: int | None = None
    role: str
    content: str | None = None
    agent_name: str | None = None
    tool_name: str | None = None
    created_at: datetime | None = None


class ChatHistoryResponse(BaseModel):
    session_id: str
    messages: list[ChatMessageOut] = Field(default_factory=list)


class ChatSessionOut(BaseModel):
    session_id: str
    shop_name: str
    last_message_at: datetime | None = None
    message_count: int = 0


class SessionListResponse(BaseModel):
    sessions: list[ChatSessionOut] = Field(default_factory=list)


class ApprovalRequest(BaseModel):
    approval_id: str
    session_id: str
    shop_name: str
    decision: str
    rejection_reason: str | None = None
    tool_output: dict[str, Any] | None = None


class CartSyncRequest(BaseModel):
    session_id: str
    shop_name: str
    cart_id: str
    cart_items: list[dict[str, Any]] = Field(default_factory=list)
    variant_id: str | None = None


class CartActionRequest(BaseModel):
    """Frontend requests server-side cart create/lines-add via gateway proxy."""
    shop_name: str
    session_id: str
    variant_id: str
    quantity: int = 1
    cart_id: str | None = None
