"""EventAnalysisContext — models for the event-driven EventAnalysisAgent.

Defines the event stream schema, analysis context, and response models.
Separate from AgentContext (which serves the conversational agents).
"""
import logging
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.external.shop_settings import ShopSettings

logger = logging.getLogger(__name__)


# ── Event Stream Schema ──────────────────────────────────────────────────


class ConsumerEvent(BaseModel):
    """A single consumer behavior event from upstream normalization layer.

    Shared fields (shop_name, customer_id, customer_email, session_id)
    live on ConsumerEventStream — not repeated per event.
    """

    event_id: str  # unique, used for idempotent dedup
    event_type: str  # e.g. page_view, product_view, add_to_cart, checkout_abandoned, etc.
    timestamp: str  # ISO 8601
    payload: dict[str, Any] = Field(default_factory=dict)

    def summary(self) -> str:
        """One-line summary for logging."""
        return f"[{self.event_type}] ts={self.timestamp} payload_keys={list(self.payload.keys())}"


class ConsumerEventStream(BaseModel):
    """A stream of consumer events submitted for analysis.

    Upstream normalizes frontend events, groups by customer + time, and
    submits as a stream. Single event is the length=1 special case.
    """

    shop_name: str
    customer_id: str | None = None
    customer_email: str | None = None
    session_id: str | None = None  # linked chatbot session if any
    events: list[ConsumerEvent]  # sorted by timestamp ascending
    stream_trigger: str | None = None  # e.g. "checkout_abandoned", "session_end", "batch_analysis"

    def summary(self) -> str:
        """Short summary for logging."""
        types = [e.event_type for e in self.events]
        return f"shop={self.shop_name} customer={self.customer_id or self.customer_email} events={types} trigger={self.stream_trigger}"


# ── Action Models ────────────────────────────────────────────────────────


class EmailContent(BaseModel):
    """Structured content for an email action."""

    to: str
    subject: str
    body: str


class SiteMessageContent(BaseModel):
    """Structured content for a site_message action."""

    title: str
    body: str
    cta_url: str = ""


ActionContent = EmailContent | SiteMessageContent


class Action(BaseModel):
    """A single outreach action produced by EventAnalysisAgent.

    action_id and status are not produced by the agent — the gateway fills
    them after persisting the action (action_id is generated server-side;
    status is derived from risk_level: low→approved, high→pending_approval).
    """

    action_id: str = ""
    action_type: Literal["email", "site_message"]
    action_content: ActionContent
    risk_level: Literal["low", "high"]
    status: Literal["approved", "pending_approval"] = "pending_approval"
    trigger_events: list[str] = Field(default_factory=list)  # event_ids that triggered this action


class ActionInput(BaseModel):
    """Action decision produced by the agent (no action_id/status — gateway fills).

    action_content is a discriminated union (EmailContent | SiteMessageContent)
    selected by action_type — this keeps the structured output strict-schema
    compatible (no free-form dict).
    """

    action_type: Literal["email", "site_message"]
    action_content: ActionContent
    risk_level: Literal["low", "high"]
    trigger_events: list[str] = Field(default_factory=list)


class EventAnalysisOutput(BaseModel):
    """Structured output from EventAnalysisAgent.

    The agent returns this directly via output_type — no tool calls needed
    to persist the action. The gateway persists the action and fills
    action_id/status.
    """

    analysis_summary: str
    should_act: bool
    action: ActionInput | None = None
    skipped_reason: str | None = None


class EventAnalysisResponse(BaseModel):
    """Response from the /events/analyze endpoint."""

    shop_name: str
    customer_id: str | None = None
    analysis_summary: str  # e.g. "用户浏览3次同商品后弃购，意图强度高"
    action: Action | None = None  # single action priority — at most 1
    skipped_reason: str | None = None  # e.g. "duplicate_action_7d", "low_intent"


# ── Agent Context ────────────────────────────────────────────────────────


class EventAnalysisContext(BaseModel):
    """Context carried through EventAnalysisAgent runs.

    Separate from AgentContext (conversational agents). Pre-populated
    by the API handler before the agent runs.
    """

    shop_name: str
    event_stream: list[ConsumerEvent]  # current event stream to analyze
    customer_id: str | None = None
    customer_email: str | None = None
    session_id: str | None = None  # linked chatbot session, used to determine online/offline
    customer_interactions: dict[str, Any] | None = None  # pre-loaded structured interaction summary
    action_history: list[dict[str, Any]] = Field(default_factory=list)  # recent actions (7d)
    user_profile: dict[str, Any] | None = None
    shop_settings: ShopSettings | None = None
    stream_trigger: str | None = None
