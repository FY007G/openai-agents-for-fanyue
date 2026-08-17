"""POST /decide — upstream backend contract adapter.

The upstream backend (see docs/agent-service-integration.md) calls
`POST {AGENT_SERVICE_URL}/decide` with a `DecisionSnapshot` and expects an
`ActionIntent` back. This route is a thin adapter:

  1. Translate DecisionSnapshot → ConsumerEventStreamSchema shape (events,
     customer_id, etc.).
  2. Reuse the shared _run_event_analysis core (same agent run as
     /events/analyze).
  3. Translate EventAnalysisOutput → ActionIntent (discriminated union,
     strict shape, no extra fields).

Differences from /events/analyze (the raw agent contract):
  - Endpoint path: /decide (not /events/analyze).
  - Field names: camelCase (storeId, shopperId, ...) vs snake_case.
  - Channel naming: in_app_card (backend) vs site_message (internal).
  - Response shape: discriminated union on `action` vs flat EventAnalysisResponse.
  - Dropped fields: action_id, status, trigger_events are NOT emitted
    (backend uses additionalProperties:false and would reject them).
  - First version drops recentActions / relevantProducts / storePolicy /
    previousState / assembledAt — EventAnalysisAgent does not currently
    consume them. They can be wired into the agent prompt later.
"""
import hashlib
import logging

from fastapi import APIRouter

from src.agent_core.event_analysis_context import ConsumerEvent, EventAnalysisOutput
from src.api.event_routes import _run_event_analysis
from src.api.schemas import (
    ActionContentSchema,
    ActionTargetSchema,
    ActIntentSchema,
    DecisionSnapshotSchema,
    NoneIntentSchema,
    RecentEventSchema,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["upstream-decide"])


# ── DecisionSnapshot → internal event stream ─────────────────────────────


def _event_id_for(idx: int, ev: RecentEventSchema) -> str:
    """Synthesize a stable event_id — backend's RecentEvent has no id field."""
    raw = f"{idx}:{ev.type}:{ev.occurredAt}"
    return "evt_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _to_event_stream(req: DecisionSnapshotSchema) -> list[ConsumerEvent]:
    return [
        ConsumerEvent(
            event_id=_event_id_for(i, ev),
            event_type=ev.type,
            timestamp=ev.occurredAt,
            payload={},
        )
        for i, ev in enumerate(req.recentEvents)
    ]


# ── EventAnalysisOutput → ActionIntent ───────────────────────────────────


def _channel_out(action_type: str) -> str:
    """Internal action_type → backend channel name."""
    if action_type == "site_message":
        return "in_app_card"
    return action_type  # email


def _headline_for(action_type: str, action_content: dict) -> str:
    """Backend unifies headline; internal uses title (site_message) / subject (email)."""
    if action_type == "site_message":
        return action_content.get("title", "")
    return action_content.get("subject", "")


def _to_action_intent(
    output: EventAnalysisOutput,
    *,
    shopper_id: str,
    known_email: str | None,
) -> ActIntentSchema | NoneIntentSchema:
    """Map EventAnalysisOutput → ActionIntent.

    Returns NoneIntentSchema when:
      - agent said should_act=false, OR
      - agent chose email channel but no recipient is available (degrade to
        none rather than emit an ActionIntent the backend would reject for
        missing target.email).
    """
    rationale = output.analysis_summary or output.skipped_reason or "no action"

    if not output.should_act or output.action is None:
        return NoneIntentSchema(action="none", rationale=rationale)

    a = output.action
    content_dict = a.action_content.model_dump()
    channel = _channel_out(a.action_type)
    headline = _headline_for(a.action_type, content_dict)
    body = content_dict.get("body", "")
    cta_url = content_dict.get("cta_url") or None
    to_email = content_dict.get("to") if a.action_type == "email" else None

    # Email channel requires a recipient. Degrade to none if missing.
    if channel == "email" and not (to_email or known_email):
        logger.warning(
            "[/decide] Email action chosen but no recipient (to=%s knownEmail=%s); degrading to none",
            to_email, known_email,
        )
        return NoneIntentSchema(
            action="none",
            rationale=f"email channel selected but no recipient available. {output.analysis_summary}",
        )

    target = ActionTargetSchema(
        clientId=shopper_id,
        email=to_email or known_email if channel == "email" else None,
    )
    content = ActionContentSchema(
        headline=headline,
        body=body,
        ctaUrl=cta_url,
    )

    return ActIntentSchema(
        action="act",
        channel=channel,
        content=content,
        target=target,
        requiresApproval=(a.risk_level == "high"),
        rationale=output.analysis_summary,
    )


# ── POST /decide ─────────────────────────────────────────────────────────


@router.post("/decide")
async def decide(req: DecisionSnapshotSchema):
    """Upstream backend entry point.

    Accepts DecisionSnapshot, runs EventAnalysisAgent, returns ActionIntent.
    On agent failure, degrades to action:none rather than 5xx (the backend's
    Inngest step would otherwise retry indefinitely).
    """
    logger.info(
        "[/decide] storeId=%s shopperId=%s state=%s events=%d",
        req.storeId, req.shopperId, req.state, len(req.recentEvents),
    )

    events = _to_event_stream(req)
    # Use funnel state as the stream trigger — agent prompt reads stream_trigger
    # to understand why this analysis was invoked.
    stream_trigger = req.state

    try:
        output = await _run_event_analysis(
            shop_name=req.storeId,
            events=events,
            customer_id=req.shopperId,
            customer_email=req.knownEmail,
            session_id=None,  # backend contract has no session_id
            stream_trigger=stream_trigger,
        )
    except Exception as e:
        logger.exception("[/decide] EventAnalysisAgent failed: %s", e)
        return NoneIntentSchema(
            action="none",
            rationale=f"agent error: {e}",
        )

    intent = _to_action_intent(
        output,
        shopper_id=req.shopperId,
        known_email=req.knownEmail,
    )
    logger.info(
        "[/decide] decision=%s channel=%s requiresApproval=%s",
        intent.action,
        getattr(intent, "channel", None),
        getattr(intent, "requiresApproval", None),
    )
    return intent
