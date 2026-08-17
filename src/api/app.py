"""FastAPI application — /chat SSE endpoint and session management."""
import hashlib
import json
import hmac
import logging
import logging.config
import os
import uuid

from agents import Agent, Runner, handoff, trace, custom_span
from agents.memory import SessionInputCallback, SessionSettings
from agents.extensions.handoff_filters import remove_all_tools
from agents.model_settings import ModelSettings
from agents.run_config import RunConfig
from agents.tracing import add_trace_processor, get_current_trace
from fastapi import FastAPI, Request, Response, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from src.agent_core.context import AgentContext
from src.external.shop_settings import ShopSettings
from src.agent_core.guardrails import (
    no_hallucinated_policies_guardrail,
    no_raw_sales_numbers_guardrail,
    no_refund_return_promises_guardrail,
    no_sensitive_data_guardrail,
    pii_guardrail,
    prompt_injection_guardrail,
    redact_pii,
)
from src.agent_core.history_filter import slim_product_tool_results
from src.agent_core.router import IntentRouter
from src.agent_core.sales_agent import create_sales_agent, is_past_tense_add_to_cart
from src.agent_core.service_agent import create_service_agent
from src.agent_core.trace_processor import LoggingTraceProcessor
from src.api.schemas import ChatRequest, ChatHistoryResponse, HealthResponse, ApprovalRequest, KnowledgeUploadResponse, CartSyncRequest, CartActionRequest
from src.api.streaming import stream_to_sse, sse_event
from src.api.hitl import store_pending_approval, load_pending_approval, remove_pending_approval
from src.api.event_routes import router as event_router
from src.api.decide_routes import router as decide_router
from src.clients import get_user_profile_store, get_shop_settings_client
from src.external.shop_registry import get_shop_registry
from src.api.perf import set_req_id, t, mark, rid as perf_rid
from src import config

logger = logging.getLogger(__name__)

# ── Logging configuration ──────────────────────────────────────────────────
# When uvicorn is started directly (via start_app.sh), logging.basicConfig
# in main.py never runs. Configure here so all Python loggers are visible.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s",
    force=True,
)

# ── Phoenix tracing (must init before agent creation so auto_instrument works) ──
from src.agent_core.phoenix_setup import init as phoenix_init
phoenix_init()

# ── LLM Router (must run before any LLM call; patches litellm.acompletion) ──
from src.llm_router import setup_router
setup_router()

# ── App + state ──────────────────────────────────────────────────────────

app = FastAPI(title="AI Sales Chatbot", version="0.2.0")


@app.on_event("shutdown")
async def _shutdown_registry():
    from src.external.shop_registry import get_shop_registry
    registry = get_shop_registry()
    await registry.close()
    logger.info("[AgentService] Shutdown complete")


@app.on_event("startup")
async def _prewarm():
    """Pre-warm MySQL pool so the first user request doesn't pay pool-creation cost.

    NOTE: LLM prewarm is intentionally omitted — sending a dummy "hi" call does NOT
    populate the SalesAgent prompt cache (different prompt prefix) and empirically
    worsens warm-path TTFT (likely rate-limit / connection churn on the provider side).
    """
    import asyncio
    from src import config as _cfg

    shops = [s.strip() for s in _cfg.PREWARM_SHOPS.split(",") if s.strip()]
    if not shops:
        return

    async def _warm_settings(shop: str):
        try:
            store = get_shop_settings_client()
            await store.get_settings(shop)
            logger.info("[Prewarm] settings warmed for shop=%s", shop)
        except Exception as e:
            logger.warning("[Prewarm] settings failed for shop=%s: %s", shop, e)

    async def _warm_registry(shop: str):
        try:
            registry = get_shop_registry()
            await registry.get_credentials(shop)
            logger.info("[Prewarm] registry warmed for shop=%s", shop)
        except Exception as e:
            logger.warning("[Prewarm] registry failed for shop=%s: %s", shop, e)

    await asyncio.gather(
        *[_warm_settings(s) for s in shops],
        *[_warm_registry(s) for s in shops],
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

# Mount event analysis routes
app.include_router(event_router)
app.include_router(decide_router)

# Create agents without cross-references first, then wire them up.
# This avoids the circular dependency: each agent needs a reference to the other.
_service_agent = create_service_agent()
_sales_agent = create_sales_agent()

# ── Wire cross-references ───────────────────────────────────────────────
# Add agent-as-tool + handoff from ServiceAgent → SalesAgent

_sales_as_tool = _sales_agent.as_tool(
    tool_name="query_shopping_options",
    tool_description=(
        "Query shopping-related options WITHOUT leaving the service flow. "
        "Use this when the user mentions wanting to buy something while "
        "handling a service issue. Returns product recommendations without "
        "transferring the conversation."
    ),
)
_service_agent.tools.append(_sales_as_tool)


class HandoffToSalesInput(BaseModel):
    reason: str
    product_id: str | None = None


async def _on_handoff_to_sales(ctx, input: HandoffToSalesInput) -> None:
    """ServiceAgent → SalesAgent: restore saved shopping state."""
    if ctx.context.saved_shopping_state:
        state = ctx.context.saved_shopping_state
        ctx.context.conversation_stage = state["stage"]
        ctx.context.current_product_id = state["product_id"]
        ctx.context.current_variant_id = state["variant_id"]
        ctx.context.collected_needs = state["collected_needs"]
        ctx.context.saved_shopping_state = None
    else:
        ctx.context.conversation_stage = "greeting"


_service_agent.handoffs.append(
    handoff(
        _sales_agent,
        on_handoff=_on_handoff_to_sales,
        input_type=HandoffToSalesInput,
        tool_name_override="transfer_to_sales_agent",
        tool_description_override=(
            "Transfer to sales agent when the user's focus has shifted to "
            "shopping, product browsing, or when they want to continue a "
            "previous shopping conversation."
        ),
        input_filter=remove_all_tools,
    ),
)

# Add agent-as-tool + handoff from SalesAgent → ServiceAgent

_service_as_tool = _service_agent.as_tool(
    tool_name="query_service_info",
    tool_description=(
        "Query service-related information WITHOUT leaving the shopping flow. "
        "Use this when the user mentions a service question while still shopping. "
        "Returns service information without transferring the conversation."
    ),
)
_sales_agent.tools.append(_service_as_tool)


class HandoffToServiceInput(BaseModel):
    reason: str
    order_id: str | None = None
    tracking_number: str | None = None
    product_id: str | None = None


async def _on_handoff_to_service(ctx, input: HandoffToServiceInput) -> None:
    """SalesAgent → ServiceAgent: save current shopping state."""
    ctx.context.saved_shopping_state = {
        "stage": ctx.context.conversation_stage,
        "product_id": ctx.context.current_product_id,
        "variant_id": ctx.context.current_variant_id,
        "collected_needs": ctx.context.collected_needs.copy(),
    }
    if input.order_id:
        ctx.context.order_id = input.order_id
    if input.tracking_number:
        ctx.context.tracking_number = input.tracking_number


_sales_agent.handoffs.append(
    handoff(
        _service_agent,
        on_handoff=_on_handoff_to_service,
        input_type=HandoffToServiceInput,
        tool_name_override="transfer_to_service_agent",
        tool_description_override=(
            "Transfer to service agent when the user's focus has shifted to "
            "post-purchase issues, order tracking, returns, or policy questions."
        ),
        input_filter=remove_all_tools,
    ),
)

# Add guardrails
_sales_agent.input_guardrails = [prompt_injection_guardrail, pii_guardrail]
_sales_agent.output_guardrails = [no_sensitive_data_guardrail, no_raw_sales_numbers_guardrail, no_refund_return_promises_guardrail]

_service_agent.input_guardrails = [prompt_injection_guardrail, pii_guardrail]
_service_agent.output_guardrails = [no_sensitive_data_guardrail, no_hallucinated_policies_guardrail, no_refund_return_promises_guardrail]

# Agent name → Agent object registry (for resolving names back to agents)
_agent_registry: dict[str, Agent[AgentContext]] = {}


def _register_agents():
    """Populate the agent name → Agent object registry."""
    _agent_registry[_sales_agent.name] = _sales_agent
    _agent_registry[_service_agent.name] = _service_agent


# Register agents for name-based lookups (used by Redis persistence)
_register_agents()

# ── Agent → allowed tool names mapping ───────────────────────────────────
# Used by _make_history_filter to strip foreign tool calls from session history.

_agent_tool_names: dict[str, set[str]] = {}


def _register_agent_tools():
    """Build a mapping from agent name to the set of tool names it can call."""
    for agent in [_sales_agent, _service_agent]:
        names = {t.name for t in agent.tools}
        for h in agent.handoffs:
            if hasattr(h, "tool_name"):
                names.add(h.tool_name)
        _agent_tool_names[agent.name] = names


_register_agent_tools()

# ── Session history filter ───────────────────────────────────────────────


def _make_history_filter(agent_name: str):
    """Return a session_input_callback that:
    1. Trims orphan history (existing behavior)
    2. Drops function_call / function_call_output pairs for tools
       not in the current agent's tool set (no synthetic replacement —
       the agent's own pre/post-tool text already carries the context,
       and synthesizing bracket summaries leaks internal tool names and
       pollutes the persisted session because the SDK treats synthetic
       items as new turn items)
    3. Slims product tool outputs
    4. Merges consecutive assistant messages
    """
    allowed = _agent_tool_names.get(agent_name, set())

    def _filter(
        history: list[dict], new_items: list[dict]
    ) -> list[dict]:
        # 1. Orphan trim — drop leading items until the first user message
        for i, item in enumerate(history):
            if item.get("role") == "user":
                history = history[i:]
                break
        else:
            history = []

        combined = history + new_items

        # 2. Identify foreign function_call ids (tools not in this agent's set)
        foreign_call_ids: set[str] = set()
        for item in combined:
            if item.get("type") == "function_call":
                tool_name = item.get("name", "")
                call_id = item.get("call_id", "")
                if tool_name not in allowed:
                    foreign_call_ids.add(call_id)

        # 3. Drop foreign function_call + function_call_output pairs entirely.
        #    The agent's own pre-tool transitional text and post-tool reply
        #    already describe what happened, so no context is lost. Avoid
        #    synthesizing replacement messages — the SDK's session persistence
        #    treats synthetic items as new turn items and persists them, which
        #    pollutes future turns with bracket-style "[Action: ...]" text.
        filtered = []
        for item in combined:
            if item.get("type") == "function_call" and item.get("call_id") in foreign_call_ids:
                continue
            if item.get("type") == "function_call_output" and item.get("call_id") in foreign_call_ids:
                continue
            filtered.append(item)

        # 4. Slim product tool outputs (description / image_url / handle / etc.)
        #    before sending to the LLM. Session keeps full data for SSE rendering.
        slim_product_tool_results(filtered)

        # 5. Merge consecutive assistant messages (e.g. pre-tool text + post-tool
        #    reply after the function_call pair is dropped) and flatten list-shaped
        #    content. SDK stores assistant content as a list of content parts
        #    (e.g. [{"type": "output_text", "text": "...", "annotations": [], "logprobs": []}]).
        #    Naive f-string conversion would produce the Python repr of that list,
        #    leaking "logprobs"/"annotations" into the prompt and sometimes into the
        #    model's reply. Extract text from list-shaped content for every assistant
        #    message, then merge consecutive ones.
        def _flatten_assistant_content(content) -> str:
            if content is None:
                return ""
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts = []
                for c in content:
                    if isinstance(c, dict) and c.get("type") == "output_text":
                        parts.append(c.get("text", "") or "")
                    elif isinstance(c, str):
                        parts.append(c)
                return "\n".join(p for p in parts if p)
            return str(content)

        merged = []
        for item in filtered:
            if item.get("role") == "assistant":
                flat_text = _flatten_assistant_content(item.get("content"))
                if (
                    merged
                    and merged[-1].get("role") == "assistant"
                ):
                    prev_text = merged[-1].get("content", "")
                    merged[-1] = {"role": "assistant", "content": f"{prev_text}\n{flat_text}" if flat_text else prev_text}
                else:
                    merged.append({"role": "assistant", "content": flat_text})
            else:
                merged.append(item)

        return merged

    return _filter


_router = IntentRouter()
from src.model_provider import provider as _model_provider

# ── Tracing ────────────────────────────────────────────────────────────────

_jsonl_path = config.TRACE_JSONL_PATH or None
_detail_log_dir = config.TRACE_DETAIL_LOG_DIR or None
add_trace_processor(LoggingTraceProcessor(jsonl_path=_jsonl_path, detail_log_dir=_detail_log_dir))

# ── Context + Agent persistence ──────────────────────────────────────────

from src.external import redis_client as _redis

_SESSION_TTL = 86400  # 24 hours

# In-memory fallbacks (used when Redis is unavailable)
_sessions: dict[str, tuple[AgentContext, str]] = {}  # session_id → (ctx, agent_name)


def _resolve_agent(agent_name: str) -> Agent[AgentContext]:
    """Look up an Agent by name. Defaults to SalesAgent if not found."""
    return _agent_registry.get(agent_name, _sales_agent)


def _session_key(shop_name: str, session_id: str) -> str:
    return f"salesagent:{shop_name}:session:{session_id}"


def _cart_key(shop_name: str, session_id: str) -> str:
    return f"customer:cart:{shop_name}:{session_id}"


async def _load_cart_snapshot(shop_name: str, session_id: str) -> dict | None:
    """Read the latest cart snapshot from Redis.

    Key format: customer:cart:<shop>:<im_id>, list of {hash, snapshot: CartSyncReq}.
    External backend writes with LPUSH, so the newest snapshot is at index 0.
    Returns the cart dict ({item_count, total_price, currency, items}) or None.
    """
    from src.external import redis_client

    try:
        elements = await redis_client.lrange(_cart_key(shop_name, session_id), 0, 0)
    except Exception as e:
        logger.warning("[cart-snapshot] lrange failed: shop=%s session=%s err=%s", shop_name, session_id, e)
        return None
    if not elements:
        return None
    try:
        data = json.loads(elements[0])
        cart = data.get("snapshot", {}).get("cart")
        if not isinstance(cart, dict):
            return None
        return cart
    except Exception as e:
        logger.warning("[cart-snapshot] decode failed: shop=%s session=%s err=%s", shop_name, session_id, e)
        return None


async def _save_session(shop_name: str, session_id: str, ctx: AgentContext, agent_name: str) -> None:
    """Persist context + current agent to Redis (with in-memory fallback)."""
    _sessions[session_id] = (ctx, agent_name)
    data = {"context": ctx.model_dump(), "agent_name": agent_name}
    await _redis.set_json(_session_key(shop_name, session_id), data, ttl=_SESSION_TTL)


async def _load_session(shop_name: str, session_id: str) -> tuple[AgentContext, str] | None:
    """Load context + agent_name from Redis (with in-memory fallback).
    Returns (ctx, agent_name) or None."""
    # In-memory first
    if session_id in _sessions:
        return _sessions[session_id]
    # Try Redis
    data = await _redis.get_json(_session_key(shop_name, session_id))
    if data:
        try:
            ctx = AgentContext(**data["context"])
            agent_name = data.get("agent_name", "SalesAgent")
            return (ctx, agent_name)
        except Exception as e:
            logger.warning(f"Failed to deserialize session for {session_id}: {e}")
    return None


# ── Chat history helpers ──────────────────────────────────────────────────


def _is_user_or_assistant(item: dict) -> bool:
    """Filter SDK session items to only user/assistant messages."""
    role = item.get("role", "")
    return role in ("user", "assistant")


def _item_to_chat_message(item: dict) -> "ChatMessage":
    """Convert a raw session item dict to a ChatMessage for the history API."""
    from src.api.schemas import ChatMessage

    role = item.get("role", "unknown")
    # Content can be a string or a list of content parts
    content = item.get("content", "")
    if isinstance(content, list):
        # Extract text from content parts
        text_parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                text_parts.append(part.get("text", ""))
            elif isinstance(part, str):
                text_parts.append(part)
        content = " ".join(text_parts)

    return ChatMessage(
        role=role,
        content=content or "",
    )


async def _get_or_create_context(req: ChatRequest, agent_name: str, intent_result=None) -> AgentContext:
    _pt = t()
    session_data = await _load_session(req.shop_name, req.session_id)
    _pt = mark("ctx.session_load", _pt, hit=session_data is not None)
    if session_data is None:
        ctx = AgentContext(
            shop_name=req.shop_name,
            customer_id=req.customer_id,
            customer_email=req.customer_email,
            session_id=req.session_id,
            language=req.language,
        )
        # Load user profile from persistence
        customer_key = req.customer_id or req.customer_email
        try:
            store = get_user_profile_store()
            profile = await store.get_profile(customer_key)
            if profile:
                ctx.user_profile = profile
        except Exception as e:
            logger.warning(f"Failed to load user profile for {customer_key}: {e}")
        _pt = mark("ctx.profile_load", _pt)
        # Load shop settings
        try:
            settings_store = get_shop_settings_client()
            ctx.shop_settings = await settings_store.get_settings(req.shop_name)
        except Exception as e:
            logger.warning("[Context] Failed to load shop settings for %s: %s", req.shop_name, e)
            ctx.shop_settings = ShopSettings()
        _pt = mark("ctx.settings_load", _pt)
        # Load product_lang from shops table
        try:
            registry = get_shop_registry()
            creds = await registry.get_credentials(req.shop_name)
            ctx.product_lang = creds.product_lang
        except Exception as e:
            logger.warning("[Context] Failed to load product_lang for %s: %s", req.shop_name, e)
        _pt = mark("ctx.creds_load", _pt)
        await _save_session(req.shop_name, req.session_id, ctx, agent_name)
        _pt = mark("ctx.save_session", _pt)
    else:
        ctx = session_data[0]
        # Sync shop_name from upstream request on every call (upstream is source of truth)
        if ctx.shop_name != req.shop_name:
            logger.info("[Context] Updating shop_name: %s → %s", ctx.shop_name, req.shop_name)
            ctx.shop_name = req.shop_name
        # Backfill session_id — older persisted sessions used `conversation_id`
        # and lost the field after rename; req.session_id is authoritative.
        if ctx.session_id != req.session_id:
            ctx.session_id = req.session_id
        # Load settings if not yet loaded
        if ctx.shop_settings is None:
            try:
                settings_store = get_shop_settings_client()
                ctx.shop_settings = await settings_store.get_settings(req.shop_name)
            except Exception as e:
                logger.warning("[Context] Failed to load shop settings: %s", e)
                ctx.shop_settings = ShopSettings()
            _pt = mark("ctx.settings_load", _pt)
        else:
            _pt = mark("ctx.settings_cached", _pt)

    if intent_result:
        if ctx.initial_intent is None:
            ctx.initial_intent = intent_result.intent

    cart = await _load_cart_snapshot(req.shop_name, req.session_id)
    if cart:
        ctx.cart_snapshot = cart
    _pt = mark("ctx.cart_load", _pt)

    return ctx


# ── Endpoints ────────────────────────────────────────────────────────────


# Max retries when LLM returns an empty response (HTTP 200 OK but no content
# and no tool_calls). Total attempts = 1 + EMPTY_RESPONSE_MAX_RETRIES.
_EMPTY_RESPONSE_MAX_RETRIES = 2


async def _run_streamed_with_empty_retry(
    current_agent: Agent,
    input_items,
    ctx: AgentContext,
    session,
    run_config: RunConfig,
    shop_name: str,
    session_id: str,
    result_holder: list,
):
    """Run Runner.run_streamed + stream_to_sse, retrying on empty LLM response.

    Empty response = stream ended without any RunItemStreamEvent (no
    MessageOutputItem, no ToolCallItem). This happens when the LLM returns
    HTTP 200 OK but the response body has no content and no tool_calls
    (observed intermittently with gemini-3.5-flash).

    On empty response: log [EmptyResponse] with trace_id/shop/session/model,
    then retry. Retry skips the transitional-phrase injection to avoid
    duplicating the placeholder. After max retries, emit an error event.

    Yields SSE lines. The final RunResult is stored in ``result_holder[0]``
    so callers can inspect interruptions / last_agent (a list is used instead
    of a return value because this is an async generator).
    """
    model_name = config.LLM_PRIMARY_MODEL
    result = None
    for attempt in range(_EMPTY_RESPONSE_MAX_RETRIES + 1):
        result = Runner.run_streamed(
            current_agent,
            input_items,
            context=ctx,
            session=session,
            run_config=run_config,
        )
        _st = mark("chat.runner_start", t())

        # Reset per-turn UI payloads before consuming the stream. These are
        # turn-scoped: any value left over from a prior turn (e.g. a stream
        # that errored before emitting) must not leak into this turn.
        ctx.ui_human_handoff = None
        ctx.ui_add_to_cart = []
        ctx.ui_checkout = None
        ctx.ui_discounts = []
        ctx.ui_reviews = []
        ctx.ui_bundles = []

        run_items_seen = False
        last_message_holder: list[str] = []

        def _mark_run_item():
            nonlocal run_items_seen
            run_items_seen = True

        def _capture_message(text: str):
            last_message_holder.clear()
            last_message_holder.append(text)

        async for sse_line in stream_to_sse(
            result.stream_events(),
            context=ctx,
            session=session,
            session_id=session_id,
            on_run_item=_mark_run_item,
            is_retry=(attempt > 0),
            on_message=_capture_message,
        ):
            yield sse_line
        mark("chat.stream_done", _st)

        if run_items_seen:
            # Persist the last assistant message so the next turn's router
            # LLM classifier has conversation context to disambiguate short
            # follow-ups (e.g. "查到了么？" after a discount-query offer).
            # Only set when the run produced real output; an empty response
            # leaves the prior value intact so the next turn still has the
            # last successful assistant text.
            if last_message_holder:
                ctx.last_assistant_message = last_message_holder[0][:500]
            result_holder.append(result)
            return

        # Empty response — log for statistics and retry
        trace_id = "-"
        try:
            _trace = get_current_trace()
            if _trace is not None:
                trace_id = _trace.trace_id
        except Exception:
            pass
        logger.warning(
            "[EmptyResponse] attempt=%d/%d trace_id=%s shop=%s session=%s model=%s",
            attempt + 1,
            _EMPTY_RESPONSE_MAX_RETRIES + 1,
            trace_id,
            shop_name,
            session_id,
            model_name,
        )
        mark("chat.empty_response_retry", t(), attempt=attempt + 1)

        if attempt >= _EMPTY_RESPONSE_MAX_RETRIES:
            yield sse_event(
                "error",
                {"message": "模型响应异常，请稍后重试"},
                session_id=session_id,
            )
            result_holder.append(result)
            return

    result_holder.append(result)


@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse()


@app.post("/chat")
async def chat(req: ChatRequest):
    """Send a message and receive a streaming SSE response."""
    set_req_id()
    _pt = t()
    # Log raw request to trace detail
    from src.agent_core.trace_processor import trace_detail_logger
    trace_detail_logger.info(
        "[ChatRequest] message=%s session_id=%s shop_name=%s customer_id=%s language=%s",
        req.message, req.session_id, req.shop_name, req.customer_id, req.language,
    )

    # 1. Route intent — always (not just first turn)
    session_data = await _load_session(req.shop_name, req.session_id)
    _pt = mark("chat.session_load", _pt, hit=session_data is not None)

    # Check for prior shopping/service context (prevents off-topic short-circuit mid-conversation)
    has_prior_context = False
    if session_data:
        ctx_existing = session_data[0]
        has_prior_context = (
            ctx_existing.conversation_stage != "greeting"
            or ctx_existing.current_product_id is not None
            or bool(ctx_existing.cart_snapshot and ctx_existing.cart_snapshot.get("items"))
        )

    # Load shop persona for LLM classifier prompt
    shop_persona = None
    try:
        settings_store = get_shop_settings_client()
        settings = await settings_store.get_settings(req.shop_name)
        shop_persona = settings.persona if settings else None
    except Exception:
        pass
    _pt = mark("chat.shop_persona_load", _pt)

    # Run 2-stage router (regex first, LLM for unmatched).
    # The LLM classifier also detects reply_lang from the user's message.
    # prev_reply_lang is passed in so the off_topic response can fall back to it
    # when reply_lang is null (ambiguous message).
    # conversation_context (last assistant message + stage + current agent) lets
    # the LLM disambiguate short follow-ups like "查到了么？" that would otherwise
    # be misrouted to ServiceAgent.
    prev_reply_lang = session_data[0].reply_lang if session_data else None
    conversation_context = None
    if session_data:
        ctx_prev, agent_prev = session_data
        conversation_context = {
            "last_assistant_message": ctx_prev.last_assistant_message,
            "conversation_stage": ctx_prev.conversation_stage,
            "current_product_id": ctx_prev.current_product_id,
            "current_agent_name": agent_prev,
        }
    with custom_span(
        "intent_router",
        data={"message_preview": req.message[:100], "has_prior_context": has_prior_context},
    ):
        intent_result = await _router.route_with_llm(
            req.message,
            shop_persona=shop_persona,
            prev_reply_lang=prev_reply_lang,
            conversation_context=conversation_context,
        )
    _pt = mark("chat.router", _pt, intent=intent_result.intent, method=intent_result.method)

    logger.info(
        "[Route] intent=%s confidence=%.2f off_topic_response=%s message=%s",
        intent_result.intent,
        intent_result.confidence,
        bool(intent_result.off_topic_response),
        req.message[:80],
    )

    # 1.5 Off-topic short-circuit: bypass Agent pipeline + session persistence
    if intent_result.intent == "off_topic" and not has_prior_context:
        response_text = intent_result.off_topic_response or "I'm a shopping and customer service assistant. How can I help you today?"
        logger.info("[Route] Off-topic short-circuit (no prior context), returning redirect")

        # Resolve reply language via the same fusion pipeline as the main path
        # so the off_topic response language is consistent and the decision is
        # persisted for the next turn's prev_reply_lang. Without this, a first-turn
        # off_topic message would leave prev_reply_lang=None for the next turn.
        from src.agent_core.lang_resolver import resolve_reply_lang
        from src.external.lang import detect_language
        off_ctx = await _get_or_create_context(req, "SalesAgent", intent_result)
        prev_reply_lang = off_ctx.reply_lang
        detected_lang, lingua_conf = detect_language(req.message)
        off_ctx.reply_lang, off_ctx.reply_lang_source = resolve_reply_lang(
            message=req.message,
            router_lang=intent_result.reply_lang,
            router_lang_confidence=intent_result.reply_lang_confidence,
            router_method=intent_result.method,
            lingua_lang=detected_lang,
            lingua_confidence=lingua_conf,
            prev_reply_lang=prev_reply_lang,
            product_lang=off_ctx.product_lang,
            lang_confidence_threshold=config.LANG_CONFIDENCE_THRESHOLD,
        )
        logger.info(
            "[Lang] off_topic reply_lang=%s source=%s detected=%s conf=%.2f router=%s/%s method=%s",
            off_ctx.reply_lang, off_ctx.reply_lang_source, detected_lang, lingua_conf,
            intent_result.reply_lang, intent_result.reply_lang_confidence, intent_result.method,
        )
        await _save_session(req.shop_name, req.session_id, off_ctx, "SalesAgent")
        off_topic_reply_lang = off_ctx.reply_lang

        async def _off_topic_stream():
            yield sse_event("text", {"token": response_text}, session_id=req.session_id)
            yield sse_event("message", {"agent": "OffTopicHandler", "text": response_text, "reply_lang": off_topic_reply_lang}, session_id=req.session_id)
            yield sse_event("done", {"off_topic": True, "reply_lang": off_topic_reply_lang}, session_id=req.session_id)

        return StreamingResponse(
            _off_topic_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # 2. Select agent based on routing result + session state
    if session_data is None:
        # First turn: select agent from routing result
        if intent_result.intent == "service":
            current_agent = _service_agent
        else:
            current_agent = _sales_agent
        ctx = await _get_or_create_context(req, current_agent.name, intent_result)
    else:
        current_agent = _resolve_agent(session_data[1])
        ctx_existing = session_data[0]

        # If stage=greeting and Router suggests a different agent, switch (corrects first-turn misrouting).
        # Guard: skip the correction when the previous turn produced no assistant
        # output (last_assistant_message is None) — e.g. after an empty LLM
        # response the stage stays "greeting" but no real turn happened, so a
        # router-driven switch would compound the error rather than fix it.
        if (
            ctx_existing.conversation_stage == "greeting"
            and ctx_existing.last_assistant_message is not None
            and intent_result.intent in ("shopping", "service")
        ):
            suggested_agent_name = "ServiceAgent" if intent_result.intent == "service" else "SalesAgent"
            if current_agent.name != suggested_agent_name:
                logger.info(
                    "[Route] Correcting misrouting: %s → %s (stage=greeting)",
                    current_agent.name, suggested_agent_name,
                )
                current_agent = _resolve_agent(suggested_agent_name)

        ctx = await _get_or_create_context(req, current_agent.name)
    _pt = mark("chat.context_construct", _pt, agent=current_agent.name)

    # Detect past-tense add-to-cart (frontend button auto-message like
    # "I've added X to my cart" / "已加入购物车了"). When true, the agent will
    # not call add_to_cart (handled by PURCHASE Routine prompt) and the
    # streaming layer will skip product_cards SSE (handled by streaming.py),
    # so the customer doesn't see a redundant product card after clicking the
    # Add-to-Cart button. Reset each turn to avoid residual state.
    ctx.skip_product_cards = is_past_tense_add_to_cart(req.message)
    if ctx.skip_product_cards:
        logger.info("[Chat] past-tense add-to-cart detected, will skip product_cards SSE")

    # 2.5 Determine reply language by fusing router LLM and lingua detections.
    # LLM is authoritative when present; lingua acts as a cross-check and
    # fallback. The resolver returns both the language and a structured source
    # label so the decision is traceable.
    from src.agent_core.lang_resolver import resolve_reply_lang
    from src.external.lang import detect_language
    prev_reply_lang = ctx.reply_lang
    detected_lang, lingua_conf = detect_language(req.message)
    ctx.reply_lang, ctx.reply_lang_source = resolve_reply_lang(
        message=req.message,
        router_lang=intent_result.reply_lang,
        router_lang_confidence=intent_result.reply_lang_confidence,
        router_method=intent_result.method,
        lingua_lang=detected_lang,
        lingua_confidence=lingua_conf,
        prev_reply_lang=prev_reply_lang,
        product_lang=ctx.product_lang,
        lang_confidence_threshold=config.LANG_CONFIDENCE_THRESHOLD,
    )
    _pt = mark("chat.lang_resolve", _pt, reply_lang=ctx.reply_lang)
    logger.info(
        "[Lang] reply_lang=%s source=%s detected=%s conf=%.2f router=%s/%s method=%s",
        ctx.reply_lang, ctx.reply_lang_source, detected_lang, lingua_conf,
        intent_result.reply_lang, intent_result.reply_lang_confidence, intent_result.method,
    )

    # 3. Run agent with streaming (wrapped in trace context)
    async def _stream():
        from agents.memory import SQLiteSession

        _history_settings = SessionSettings(limit=config.SESSION_HISTORY_ITEMS_LIMIT)
        session = SQLiteSession(
            session_id=req.session_id,
            db_path="sessions.db",
            session_settings=_history_settings,
        )
        # Redact PII before sending to the LLM
        redacted_message = redact_pii(req.message)
        input_items = [{"content": redacted_message, "role": "user"}]

        run_config = RunConfig(
            model_provider=_model_provider,
            model_settings=ModelSettings(
                include_usage=True,
                extra_body=config.gemini_thinking_extra_body(),
            ),
            session_input_callback=_make_history_filter(current_agent.name),
            tool_not_found_behavior="return_error_to_model",
        )

        with trace(
            "Sales Chatbot",
            group_id=req.session_id,
            metadata={
                "shop_name": ctx.shop_name or "",
                "customer_id": ctx.customer_id or "",
                "router": {
                    "intent": intent_result.intent,
                    "confidence": intent_result.confidence,
                    "method": intent_result.method,
                    "matched_rule_index": intent_result.matched_rule_index,
                    "matched_text": intent_result.matched_text,
                    "off_topic_response": intent_result.off_topic_response,
                },
            },
        ):
            # Capture pre-turn agent context snapshot
            with custom_span("agent_context_snapshot", data={
                "sdk_span_type": "agent_context_snapshot",
                "agent_name": current_agent.name,
                "conversation_stage": ctx.conversation_stage,
                "current_product_id": ctx.current_product_id,
                "collected_needs": ctx.collected_needs,
                "order_id": ctx.order_id,
                "reply_lang": ctx.reply_lang,
                "reply_lang_source": ctx.reply_lang_source,
                "initial_intent": ctx.initial_intent,
            }):
                pass

            # Capture system prompt snapshot (gated — rebuilds the full prompt
            # string every turn, which is pure tracing overhead on the TTFT path)
            if config.TRACE_SYSTEM_PROMPT:
                try:
                    from agents import RunContextWrapper as _RCW
                    _rcw = _RCW(context=ctx)
                    _prompt = current_agent.instructions(_rcw, current_agent) if callable(current_agent.instructions) else str(current_agent.instructions or "")
                    with custom_span("system_prompt_snapshot", data={
                        "sdk_span_type": "system_prompt_snapshot",
                        "agent_name": current_agent.name,
                        "prompt_length": len(_prompt),
                        "prompt_full": _prompt,
                    }):
                        pass
                except Exception:
                    pass  # non-critical; skip if instructions call fails

            _result_holder: list = []
            async for sse_line in _run_streamed_with_empty_retry(
                current_agent,
                input_items,
                ctx,
                session,
                run_config,
                req.shop_name,
                req.session_id,
                _result_holder,
            ):
                yield sse_line
            result = _result_holder[0] if _result_holder else None

        # After run completes, persist updated context
        agent_to_save = result.last_agent.name if result.last_agent else current_agent.name
        await _save_session(req.shop_name, req.session_id, ctx, agent_to_save)
        mark("chat.session_save", t())
        if result.last_agent and result.last_agent != current_agent:
            logger.info(f"[Session {req.session_id}] Agent changed: {current_agent.name} → {result.last_agent.name}")

        # Check for HITL interruptions (tools needing approval)
        if result.interruptions:
            approval_id = str(uuid.uuid4())

            # Serialize RunState for later resumption
            state = result.to_state()
            state_json = state.to_json(context_serializer=lambda x: x.model_dump() if hasattr(x, "model_dump") else {})

            # Extract interruption args (needed to build data events,
            # but NOT stored or sent to frontend)
            interruption_details = []
            interruption_args = {}
            for item in result.interruptions:
                raw = item.raw_item
                args = {}
                if isinstance(raw, dict):
                    args = raw.get("arguments", {})
                elif hasattr(raw, "arguments"):
                    args = raw.arguments
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except (json.JSONDecodeError, TypeError):
                        args = {}
                interruption_details.append({"tool_name": item.tool_name})
                interruption_args[item.tool_name] = args

            await store_pending_approval(
                shop_name=req.shop_name,
                approval_id=approval_id,
                session_id=req.session_id,
                state_json=state_json,
                interruptions=interruption_details,
            )

            # Emit data events + pure-signal approval_required
            for detail in interruption_details:
                tool = detail["tool_name"]

                yield sse_event("approval_required", {
                    "approval_id": approval_id,
                    "tool": tool,
                }, session_id=req.session_id)

            yield sse_event("done", {"paused": True, "approval_id": approval_id, "reply_lang": ctx.reply_lang}, session_id=req.session_id)
        else:
            yield sse_event("done", {"reply_lang": ctx.reply_lang}, session_id=req.session_id)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/chat/{session_id}/history", response_model=ChatHistoryResponse)
async def chat_history(session_id: str, limit: int = 50):
    """Get conversation history for a session by reading from SQLite."""
    from agents.memory import SQLiteSession

    session = SQLiteSession(session_id=session_id, db_path="sessions.db")
    items = await session.get_items(limit=limit)
    messages = [_item_to_chat_message(item) for item in items if _is_user_or_assistant(item)]
    return ChatHistoryResponse(
        session_id=session_id,
        messages=messages,
    )


@app.post("/chat/approve")
async def approve_tool_call(req: ApprovalRequest):
    """Approve or reject a pending HITL tool call.

    After the frontend receives an approval_required SSE event, it should
    present the user with a confirmation UI. When the user decides,
    POST here with the approval_id and decision.
    """
    from agents import RunState

    pa = await load_pending_approval(req.shop_name, req.approval_id)
    if pa is None:
        return {"error": "Approval not found or expired", "approval_id": req.approval_id}

    if pa.session_id != req.session_id:
        return {"error": "Session mismatch", "approval_id": req.approval_id}

    try:
        # Deserialize RunState
        state = await RunState.from_json(
            pa.state_json,
            agents=[_sales_agent, _service_agent],
            context_type=AgentContext,
        )

        # Resolve each interruption
        interruptions = state.get_interruptions()
        for item in interruptions:
            if req.decision == "approve":
                if req.tool_output:
                    tool_name = getattr(item, 'tool_name', None) or ''
                    _hitl_tool_type = tool_name if tool_name else None
                    _hitl_tool_output = req.tool_output
                else:
                    _hitl_tool_output = None
                    _hitl_tool_type = None

                state.approve(item)
            else:
                state.reject(item, rejection_message=req.rejection_reason or "User declined")

        # Resume the run with streaming
        session_data = await _load_session(req.shop_name, req.session_id)
        if session_data:
            ctx, agent_name = session_data
            current_agent = _resolve_agent(agent_name)
        else:
            current_agent = _sales_agent
            ctx = AgentContext(shop_name=req.shop_name)

        # Pre-store tool_output on context for HITL resume (return_tool still uses HITL)
        if req.decision == "approve" and req.tool_output:
            logger.info(
                "[HITL] Pre-storing tool_output on ctx for tool=%s",
                _hitl_tool_type,
            )

        async def _stream():
            from agents.memory import SQLiteSession

            _history_settings = SessionSettings(limit=config.SESSION_HISTORY_ITEMS_LIMIT)
            session = SQLiteSession(
                session_id=req.session_id,
                db_path="sessions.db",
                session_settings=_history_settings,
            )

            run_config = RunConfig(
                model_provider=_model_provider,
                model_settings=ModelSettings(include_usage=True),
                session_input_callback=_make_history_filter(current_agent.name),
                tool_not_found_behavior="return_error_to_model",
            )

            with trace(
                "Sales Chatbot (HITL resume)",
                group_id=req.session_id,
                metadata={
                    "shop_name": ctx.shop_name or "",
                    "approval_decision": req.decision,
                },
            ):
                result = Runner.run_streamed(
                    current_agent,
                    state=state,
                    context=ctx,
                    session=session,
                    run_config=run_config,
                )

                async for sse_line in stream_to_sse(result.stream_events(), context=ctx, session=session):
                    yield sse_line

            # After run completes, persist updated context
            agent_to_save = result.last_agent.name if result.last_agent else current_agent.name
            await _save_session(req.shop_name, req.session_id, ctx, agent_to_save)

            # Check for further interruptions (multi-tool approval)
            if result.interruptions:
                approval_id = str(uuid.uuid4())
                new_state = result.to_state()
                new_state_json = new_state.to_json(
                    context_serializer=lambda x: x.model_dump() if hasattr(x, "model_dump") else {}
                )
                interruption_details = []
                interruption_args = {}
                for item in result.interruptions:
                    raw = item.raw_item
                    args = {}
                    if isinstance(raw, dict):
                        args = raw.get("arguments", {})
                    elif hasattr(raw, "arguments"):
                        args = raw.arguments
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except (json.JSONDecodeError, TypeError):
                            args = {}
                    interruption_details.append({"tool_name": item.tool_name})
                    interruption_args[item.tool_name] = args
                await store_pending_approval(
                    shop_name=req.shop_name,
                    approval_id=approval_id,
                    session_id=req.session_id,
                    state_json=new_state_json,
                    interruptions=interruption_details,
                )
                for detail in interruption_details:
                    tool = detail["tool_name"]

                    yield sse_event("approval_required", {
                        "approval_id": approval_id,
                        "tool": tool,
                    })
                yield sse_event("done", {"paused": True, "approval_id": approval_id})
            else:
                yield sse_event("done", {})

        # Clean up the resolved approval
        await remove_pending_approval(req.shop_name, req.approval_id)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    except Exception as e:
        logger.error(f"[approve_tool_call] Error resuming run: {e}")
        await remove_pending_approval(req.shop_name, req.approval_id)
        return {"error": f"Failed to resume: {str(e)[:200]}"}


@app.post("/chat/sync-cart")
async def sync_cart(req: "CartSyncRequest"):
    """Frontend calls this after executing Shopify Cart API to write results
    back to session context. Does NOT resume an agent run — just persists state."""
    session_data = await _load_session(req.shop_name, req.session_id)
    if not session_data:
        logger.warning("[sync-cart] Session not found: shop=%s session=%s", req.shop_name, req.session_id)
        return {"error": "Session not found"}
    ctx, agent_name = session_data
    if req.variant_id:
        ctx.current_variant_id = req.variant_id
    await _save_session(req.shop_name, req.session_id, ctx, agent_name)
    logger.info(
        "[sync-cart] Updated cart state: shop=%s session=%s cart_id=%s items=%d",
        req.shop_name, req.session_id, req.cart_id, len(req.cart_items),
    )
    return {"status": "ok"}


@app.post("/chat/cart")
async def cart_action(req: "CartActionRequest"):
    """Server-side cart create/add. Frontend calls this via gateway proxy
    to avoid exposing the Storefront Access Token."""
    from src.clients import get_shopify_client_async

    try:
        client = await get_shopify_client_async(req.shop_name)
    except Exception as e:
        logger.error("[cart] ShopifyClient load failed: shop=%s err=%s", req.shop_name, e)
        return {"error": f"Shop not found: {req.shop_name}"}

    try:
        if req.cart_id:
            result = await client.cart_lines_add(req.cart_id, req.variant_id, req.quantity)
        else:
            result = await client.cart_create(req.variant_id, req.quantity)
    except Exception as e:
        logger.error("[cart] Cart API failed: shop=%s err=%s", req.shop_name, e)
        return {"error": f"Cart API error: {str(e)[:200]}"}

    logger.info("[cart] OK: shop=%s cart_id=%s qty=%d", req.shop_name, result.get("cart_id"), req.quantity)
    return result


# ── Shopify Webhook ─────────────────────────────────────────────────────


def _verify_shopify_webhook(body: bytes, hmac_header: str) -> bool:
    """Verify Shopify webhook HMAC-SHA256 signature."""
    if not config.SHOPIFY_WEBHOOK_SECRET:
        return False
    import base64
    digest = hmac.new(
        config.SHOPIFY_WEBHOOK_SECRET.encode("utf-8"),
        body,
        hashlib.sha256,
    ).digest()
    computed = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(computed, hmac_header)


@app.post("/webhook/shopify")
async def shopify_webhook(request: Request):
    """Receive Shopify webhooks.

    Topics handled:
    - orders/create: Update user profile with purchase data
    """
    body = await request.body()
    hmac_header = request.headers.get("X-Shopify-Hmac-Sha256", "")

    # Verify signature
    if config.SHOPIFY_WEBHOOK_SECRET and not _verify_shopify_webhook(body, hmac_header):
        return Response(status_code=401, content="Invalid signature")

    topic = request.headers.get("X-Shopify-Topic", "")
    try:
        import json
        payload = json.loads(body)
    except json.JSONDecodeError:
        return Response(status_code=400, content="Invalid JSON")

    # Process webhook based on topic
    if topic == "orders/create":
        await _handle_order_created(payload)

    # Always return 200 quickly — Shopify retries on non-200
    return Response(status_code=200)


async def _handle_order_created(payload: dict) -> None:
    """Update user profile with purchase data from an orders/create webhook."""
    customer = payload.get("customer", {})
    customer_id = customer.get("id")
    email = customer.get("email")

    if not customer_id and not email:
        logger.warning("[webhook] orders/create: no customer ID or email")
        return

    # Update user profile behavioral signals
    key = str(customer_id) if customer_id else email
    total_price = float(payload.get("total_price", 0))

    try:
        store = get_user_profile_store()
        existing = await store.get_profile(key) or {}
        behavioral = existing.get("behavioral", {})
        behavioral["purchase_count"] = behavioral.get("purchase_count", 0) + 1
        prev_avg = behavioral.get("avg_order_value", 0)
        count = behavioral["purchase_count"]
        behavioral["avg_order_value"] = round(
            (prev_avg * (count - 1) + total_price) / count, 2
        )

        await store.update_profile(key, {"behavioral": behavioral})
        logger.info(f"[webhook] Updated profile for {key}: purchase_count={count}, avg={behavioral['avg_order_value']}")
    except Exception as e:
        logger.error(f"[webhook] Failed to update profile: {e}")


# ── Knowledge Upload ────────────────────────────────────────────────────

_ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx", ".txt", ".md", ".csv"}
_MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10 MB


@app.post("/admin/knowledge/upload", response_model=KnowledgeUploadResponse)
async def knowledge_upload(
    file: UploadFile = File(...),
    shop_name: str = "",
):
    """Upload a knowledge document for indexing.

    Accepted formats: PDF, DOC, DOCX, TXT, MD, CSV. Max 10MB.
    The document is saved to disk; indexing into ES is deferred.
    """
    # Validate extension
    filename = file.filename or "unknown"
    ext = os.path.splitext(filename)[1].lower()
    if ext not in _ALLOWED_EXTENSIONS:
        return KnowledgeUploadResponse(
            filename=filename,
            size=0,
            status="rejected",
            message=f"Unsupported file type: {ext}. Allowed: {', '.join(sorted(_ALLOWED_EXTENSIONS))}",
        )

    # Read and validate size
    content = await file.read()
    if len(content) > _MAX_UPLOAD_SIZE:
        return KnowledgeUploadResponse(
            filename=filename,
            size=len(content),
            status="rejected",
            message=f"File too large: {len(content)} bytes. Max: {_MAX_UPLOAD_SIZE} bytes.",
        )

    # Save to upload directory (organized by shop_name/documents/)
    upload_dir = os.path.join(config.KNOWLEDGE_UPLOAD_DIR, shop_name, "documents") if shop_name else config.KNOWLEDGE_UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    save_path = os.path.join(upload_dir, filename)

    # Avoid overwriting — append timestamp if file exists
    if os.path.exists(save_path):
        stem, ext_with_dot = os.path.splitext(filename)
        import time
        save_path = os.path.join(upload_dir, f"{stem}_{int(time.time())}{ext_with_dot}")

    with open(save_path, "wb") as f:
        f.write(content)

    logger.info(f"[knowledge_upload] Saved {filename} ({len(content)} bytes) to {save_path}")

    # TODO: Trigger indexing pipeline (file_parse_and_split)

    return KnowledgeUploadResponse(
        filename=filename,
        size=len(content),
        status="uploaded",
        message="Document uploaded and queued for indexing.",
    )
