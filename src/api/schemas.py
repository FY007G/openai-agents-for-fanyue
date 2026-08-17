"""Request/response models for the chat API."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    message: str
    session_id: str
    shop_name: str
    customer_id: str | None = None
    customer_email: str | None = None
    language: str = "en"


class ChatMessage(BaseModel):
    role: str  # "user" | "assistant" | "system"
    content: str
    tool_name: str | None = None
    agent_name: str | None = None


class ChatHistoryResponse(BaseModel):
    session_id: str
    messages: list[ChatMessage] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: str = "ok"


class ApprovalRequest(BaseModel):
    approval_id: str
    session_id: str
    shop_name: str
    decision: Literal["approve", "reject"]
    rejection_reason: str | None = None
    tool_output: dict[str, Any] | None = None


class CartSyncRequest(BaseModel):
    """Frontend sends this after executing Shopify Cart API to sync state."""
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


class KnowledgeUploadResponse(BaseModel):
    filename: str
    size: int
    status: str
    message: str


# ── Event Analysis API schemas ───────────────────────────────────────────


class ConsumerEventSchema(BaseModel):
    """Single consumer event in the event stream.

    Shared fields (shop_name, customer_id, customer_email, session_id)
    live on ConsumerEventStreamSchema — not repeated per event.
    """
    event_id: str
    event_type: str
    timestamp: str
    payload: dict[str, Any] = Field(default_factory=dict)


class ConsumerEventStreamSchema(BaseModel):
    """Event stream submitted for analysis."""
    shop_name: str
    customer_id: str | None = None
    customer_email: str | None = None
    session_id: str | None = None
    events: list[ConsumerEventSchema]
    stream_trigger: str | None = None


class ActionSchema(BaseModel):
    """A single outreach action in the response.

    action_id and status are placeholders from the agent — the gateway fills
    the real action_id (uuid) and derives status from risk_level
    (low→approved, high→pending_approval) after persisting.
    """
    action_id: str = ""
    action_type: Literal["email", "site_message"]
    action_content: dict[str, Any]
    risk_level: Literal["low", "high"]
    status: Literal["approved", "pending_approval"] = "pending_approval"
    trigger_events: list[str] = Field(default_factory=list)


class EventAnalysisResponseSchema(BaseModel):
    """Response from /events/analyze."""
    shop_name: str
    customer_id: str | None = None
    analysis_summary: str
    action: ActionSchema | None = None
    skipped_reason: str | None = None


class ActionApprovalRequest(BaseModel):
    """Request to approve/reject a pending action."""
    shop_name: str
    decision: Literal["approve", "reject"]


# ── Upstream backend contract: POST /decide ──────────────────────────────
# Mirrors @algoshop/contracts DecisionSnapshot + ActionIntent. Strict shapes:
# extra=False (additionalProperties:false) so backend boundary validation
# (Zod safeParse) does not reject. Field names match the backend exactly
# (camelCase), not our internal snake_case.

FunnelState = Literal["browsing", "engaged", "cart_active", "checkout_started", "converted"]
RecentEventType = Literal[
    "page_viewed",
    "product_viewed",
    "collection_viewed",
    "search_submitted",
    "product_added_to_cart",
    "checkout_started",
    "checkout_completed",
    "card_shown",
    "card_clicked",
]
ActionChannel = Literal["in_app_card", "email"]
AutonomyLevel = Literal["suggest_only", "auto_low_risk", "auto_all"]


class RecentEventSchema(BaseModel):
    """Single event in DecisionSnapshot.recentEvents (only type + occurredAt)."""
    model_config = ConfigDict(extra="forbid")
    type: RecentEventType
    occurredAt: str


class RecentActionSchema(BaseModel):
    """Recent action taken on this shopper. Captured but unused in v1."""
    model_config = ConfigDict(extra="forbid")
    channel: ActionChannel
    sceneId: str
    status: Literal["pending", "delivered", "converted", "failed", "cancelled"]
    at: str


class RelevantProductSchema(BaseModel):
    """Relevant product context. Captured but unused in v1."""
    model_config = ConfigDict(extra="forbid")
    productId: str
    title: str


class StorePolicySchema(BaseModel):
    """Merchant policy constraints. Captured but unused in v1."""
    model_config = ConfigDict(extra="forbid")
    autonomyLevel: AutonomyLevel
    quietHours: bool


class DecisionSnapshotSchema(BaseModel):
    """Inbound request from upstream backend's HttpAgentClient.

    Maps to @algoshop/contracts DecisionSnapshot. See
    docs/agent-service-integration.md §2.
    """
    model_config = ConfigDict(extra="forbid")
    storeId: str
    shopperId: str
    state: FunnelState
    previousState: FunnelState | None = None
    knownEmail: str | None = None
    recentEvents: list[RecentEventSchema]
    recentActions: list[RecentActionSchema] = Field(default_factory=list)
    relevantProducts: list[RelevantProductSchema] = Field(default_factory=list)
    storePolicy: StorePolicySchema
    assembledAt: str


class ActionContentSchema(BaseModel):
    """Content block shared by both action channels (in_app_card / email)."""
    model_config = ConfigDict(extra="forbid")
    headline: str
    body: str
    ctaLabel: str | None = None
    ctaUrl: str | None = None
    discountCode: str | None = None


class ActionTargetSchema(BaseModel):
    """Action target. clientId required; email required when channel=email."""
    model_config = ConfigDict(extra="forbid")
    clientId: str
    email: str | None = None


class ActIntentSchema(BaseModel):
    """ActionIntent 'act' branch — single outreach action."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["act"]
    channel: ActionChannel
    content: ActionContentSchema
    target: ActionTargetSchema
    requiresApproval: bool
    rationale: str
    sceneId: str = "event_analysis"


class NoneIntentSchema(BaseModel):
    """ActionIntent 'none' branch — no action this turn."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["none"]
    rationale: str
