"""Event analysis API route — /events/analyze only.

The agent produces a structured decision (EventAnalysisOutput). The gateway
persists the action, drives approval state, and executes delivery (email via
SMTP, site message via SSE). This route is a thin wrapper that runs the agent
and forwards its decision to the caller (the gateway).
"""
import logging

from agents.model_settings import ModelSettings
from agents.run_config import RunConfig
from fastapi import APIRouter, HTTPException

from agents import Runner, trace
from src.agent_core.event_analysis_agent import create_event_analysis_agent
from src.agent_core.event_analysis_context import (
    ConsumerEvent,
    EventAnalysisContext,
    EventAnalysisOutput,
)
from src.api.schemas import (
    ActionSchema,
    ConsumerEventStreamSchema,
    EventAnalysisResponseSchema,
)
from src.model_provider import provider as _model_provider

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events", tags=["event-analysis"])

# ── Run config (same model provider as main chat flow) ────────────────

_run_config = RunConfig(
    model_provider=_model_provider,
    model_settings=ModelSettings(include_usage=True),
    tool_not_found_behavior="return_error_to_model",
)

# ── Agent singleton (lazy) ──────────────────────────────────────────────

_event_analysis_agent = None


def _get_event_analysis_agent():
    global _event_analysis_agent
    if _event_analysis_agent is None:
        _event_analysis_agent = create_event_analysis_agent()
    return _event_analysis_agent


# ── Core agent run (shared by /events/analyze and /decide) ───────────────


async def _run_event_analysis(
    *,
    shop_name: str,
    events: list[ConsumerEvent],
    customer_id: str | None,
    customer_email: str | None,
    session_id: str | None,
    stream_trigger: str | None,
) -> EventAnalysisOutput:
    """Run EventAnalysisAgent on an event stream and return the structured output.

    Shared by /events/analyze (raw agent contract) and /decide (upstream
    backend contract with adapter translation). Returns the raw
    EventAnalysisOutput so each route can map it to its own response schema.
    """
    # Pre-load user profile for the agent (best-effort; agent can also call get_user_profile)
    user_profile = None
    customer_key = customer_id or customer_email
    if customer_key:
        try:
            from src.clients import get_user_profile_store
            profile_store = get_user_profile_store()
            user_profile = await profile_store.get_profile(customer_key)
        except Exception as e:
            logger.warning("[_run_event_analysis] Pre-load user profile failed: %s", e)

    # Build agent context
    ctx = EventAnalysisContext(
        shop_name=shop_name,
        event_stream=events,
        customer_id=customer_id,
        customer_email=customer_email,
        session_id=session_id,
        customer_interactions=None,
        action_history=[],
        user_profile=user_profile,
        stream_trigger=stream_trigger,
    )

    # Run the agent
    agent = _get_event_analysis_agent()

    with trace(
        "EventAnalysisAgent",
        metadata={
            "shop_name": shop_name,
            "customer_id": customer_id or "",
            "event_count": len(events),
            "stream_trigger": stream_trigger or "",
        },
    ):
        result = await Runner.run(
            agent,
            input="Analyze this event stream and decide on outreach action.",
            context=ctx,
            run_config=_run_config,
        )

    return result.final_output


def _to_event_analysis_response(
    output: EventAnalysisOutput,
    *,
    shop_name: str,
    customer_id: str | None,
) -> EventAnalysisResponseSchema:
    """Map EventAnalysisOutput → EventAnalysisResponseSchema (the /events/analyze contract)."""
    action_schema = None
    if output.should_act and output.action is not None:
        a = output.action
        action_schema = ActionSchema(
            action_id="",  # gateway fills after save
            action_type=a.action_type,
            action_content=a.action_content.model_dump(),
            risk_level=a.risk_level,
            status="pending_approval",  # gateway derives from risk_level
            trigger_events=a.trigger_events,
        )

    return EventAnalysisResponseSchema(
        shop_name=shop_name,
        customer_id=customer_id,
        analysis_summary=output.analysis_summary,
        action=action_schema,
        skipped_reason=output.skipped_reason if not output.should_act else None,
    )


# ── POST /events/analyze ────────────────────────────────────────────────


@router.post("/analyze", response_model=EventAnalysisResponseSchema)
async def analyze_events(req: ConsumerEventStreamSchema):
    """Receive an event stream, run EventAnalysisAgent, return the structured decision.

    The agent returns an EventAnalysisOutput (analysis_summary, should_act,
    action, skipped_reason). We map it to EventAnalysisResponseSchema and
    return to the gateway, which persists and executes the action.
    """
    logger.info("[/events/analyze] %s", req.shop_name)

    if not req.events:
        raise HTTPException(status_code=400, detail="Event stream must contain at least 1 event")

    events = [
        ConsumerEvent(
            event_id=e.event_id,
            event_type=e.event_type,
            timestamp=e.timestamp,
            payload=e.payload,
        )
        for e in req.events
    ]

    output = await _run_event_analysis(
        shop_name=req.shop_name,
        events=events,
        customer_id=req.customer_id,
        customer_email=req.customer_email,
        session_id=req.session_id,
        stream_trigger=req.stream_trigger,
    )
    logger.info("[/events/analyze] Agent completed: should_act=%s", output.should_act)

    return _to_event_analysis_response(output, shop_name=req.shop_name, customer_id=req.customer_id)
