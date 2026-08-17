"""Tests for EventAnalysisAgent — models, structured output, tools, and API endpoint.

The agent now produces a structured EventAnalysisOutput decision (no
create_*_action tool calls, no local action_log_store). The gateway
persists and executes actions. These tests cover:
- Unit: model validation, EventAnalysisOutput structure
- Integration: tool execution (get_user_profile, get_customer_outreach_history via gateway_client)
- API: /events/analyze with mocked agent final_output
- E2E: full flow against running server (marked @pytest.mark.e2e)
"""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agent_core.event_analysis_context import (
    Action,
    ActionInput,
    ConsumerEvent,
    ConsumerEventStream,
    EmailContent,
    EventAnalysisContext,
    EventAnalysisOutput,
    EventAnalysisResponse,
    SiteMessageContent,
)

# ── Constants ─────────────────────────────────────────────────────────────

SHOP = "your-shop.myshopify.com"
CUSTOMER_ID = "cust_001"
CUSTOMER_EMAIL = "shopper@example.com"


# ── Helpers ───────────────────────────────────────────────────────────────


def _make_event(event_id: str, event_type: str, payload: dict | None = None, **overrides) -> ConsumerEvent:
    """Create a ConsumerEvent with sensible defaults."""
    defaults = dict(
        event_id=event_id,
        event_type=event_type,
        timestamp="2026-06-14T09:00:00Z",
        payload=payload or {},
    )
    defaults.update(overrides)
    return ConsumerEvent(**defaults)


def _make_stream(events: list[ConsumerEvent], **overrides) -> ConsumerEventStream:
    """Create a ConsumerEventStream from a list of events."""
    defaults = dict(
        shop_name=SHOP,
        customer_id=CUSTOMER_ID,
        customer_email=CUSTOMER_EMAIL,
        events=events,
    )
    defaults.update(overrides)
    return ConsumerEventStream(**defaults)


def _make_run_context(ctx: EventAnalysisContext):
    """Create a RunContextWrapper-like mock for tool calls."""
    wrapper = MagicMock()
    wrapper.context = ctx
    wrapper.tool_name = "test_tool"
    wrapper.run_config = None
    return wrapper


# ── Unit: Model Validation ───────────────────────────────────────────────


class TestConsumerEventModel:
    def test_basic_event(self):
        e = _make_event("evt_1", "page_view", {"url": "/collections"})
        assert e.event_id == "evt_1"
        assert e.event_type == "page_view"
        assert e.payload["url"] == "/collections"

    def test_event_with_all_fields(self):
        e = ConsumerEvent(
            event_id="evt_full",
            event_type="product_view",
            timestamp="2026-06-14T10:00:00Z",
            payload={"product_id": "gid://shopify/Product/1", "price": 29.99},
        )
        assert e.payload["price"] == 29.99

    def test_event_summary(self):
        e = _make_event("evt_1", "add_to_cart", {"product_id": "p1"})
        s = e.summary()
        assert "add_to_cart" in s


class TestConsumerEventStreamModel:
    def test_single_event_stream(self):
        events = [_make_event("evt_1", "session_end")]
        stream = _make_stream(events, stream_trigger="session_end")
        assert len(stream.events) == 1
        assert stream.stream_trigger == "session_end"

    def test_multi_event_stream(self):
        events = [
            _make_event("evt_1", "product_view", {"product_id": "p1"}, timestamp="2026-06-14T09:00:00Z"),
            _make_event("evt_2", "add_to_cart", {"product_id": "p1"}, timestamp="2026-06-14T09:05:00Z"),
            _make_event("evt_3", "checkout_abandoned", {}, timestamp="2026-06-14T09:20:00Z"),
        ]
        stream = _make_stream(events, stream_trigger="checkout_abandoned")
        assert len(stream.events) == 3
        assert stream.summary()

    def test_empty_stream(self):
        stream = ConsumerEventStream(shop_name=SHOP, events=[])
        assert len(stream.events) == 0


class TestActionModel:
    def test_email_action_with_defaults(self):
        """action_id and status have defaults — gateway fills them later."""
        a = Action(
            action_type="email",
            action_content=EmailContent(to="a@b.com", subject="Hi", body="Hello"),
            risk_level="low",
        )
        assert a.action_type == "email"
        assert a.risk_level == "low"
        assert a.action_id == ""
        assert a.status == "pending_approval"
        assert a.trigger_events == []

    def test_site_message_action_explicit_fields(self):
        a = Action(
            action_id="act_2",
            action_type="site_message",
            action_content=SiteMessageContent(title="Sale!", body="20% off", cta_url="/sale"),
            risk_level="high",
            status="pending_approval",
            trigger_events=["evt_1"],
        )
        assert a.status == "pending_approval"
        assert a.trigger_events == ["evt_1"]


class TestActionInputModel:
    def test_action_input_minimal(self):
        ai = ActionInput(
            action_type="email",
            action_content=EmailContent(to="a@b.com", subject="Hi", body="Hello"),
            risk_level="low",
        )
        assert ai.action_type == "email"
        assert ai.trigger_events == []

    def test_action_input_with_trigger_events(self):
        ai = ActionInput(
            action_type="site_message",
            action_content=SiteMessageContent(title="Sale!", body="20% off", cta_url="/sale"),
            risk_level="high",
            trigger_events=["evt_1", "evt_2"],
        )
        assert ai.trigger_events == ["evt_1", "evt_2"]


class TestEventAnalysisOutputModel:
    def test_output_with_action(self):
        out = EventAnalysisOutput(
            analysis_summary="High intent checkout abandonment",
            should_act=True,
            action=ActionInput(
                action_type="email",
                action_content=EmailContent(to="a@b.com", subject="Hi", body="Hello"),
                risk_level="low",
                trigger_events=["evt_1"],
            ),
        )
        assert out.should_act is True
        assert out.action is not None
        assert out.skipped_reason is None

    def test_output_skipped(self):
        out = EventAnalysisOutput(
            analysis_summary="Low intent, skipping",
            should_act=False,
            skipped_reason="low_intent",
        )
        assert out.should_act is False
        assert out.action is None
        assert out.skipped_reason == "low_intent"


class TestEventAnalysisResponseModel:
    def test_response_with_action(self):
        resp = EventAnalysisResponse(
            shop_name=SHOP,
            customer_id=CUSTOMER_ID,
            analysis_summary="High intent checkout abandonment",
            action=Action(
                action_id="act_1",
                action_type="email",
                action_content=EmailContent(to="a@b.com", subject="Hi", body="Hello"),
                risk_level="low",
                status="approved",
                trigger_events=["evt_1"],
            ),
        )
        assert resp.action is not None
        assert resp.skipped_reason is None

    def test_response_skipped(self):
        resp = EventAnalysisResponse(
            shop_name=SHOP,
            customer_id=CUSTOMER_ID,
            analysis_summary="Low intent, skipping",
            action=None,
            skipped_reason="low_intent",
        )
        assert resp.action is None
        assert resp.skipped_reason == "low_intent"


class TestEventAnalysisContextModel:
    def test_context_with_preloaded_data(self):
        ctx = EventAnalysisContext(
            shop_name=SHOP,
            event_stream=[_make_event("evt_1", "page_view")],
            customer_id=CUSTOMER_ID,
            user_profile={"name": "Alice"},
        )
        assert ctx.user_profile["name"] == "Alice"
        assert ctx.action_history == []  # no longer pre-loaded; defaults to empty


# ── Integration: Tools ───────────────────────────────────────────────────


class TestGetUserProfileTool:
    @pytest.mark.asyncio
    async def test_returns_preloaded_profile(self):
        from src.tools.event_analysis.get_user_profile import get_user_profile

        profile = {"name": "Alice", "preferences": {"style": "casual"}}
        ctx = EventAnalysisContext(
            shop_name=SHOP,
            event_stream=[_make_event("evt_1", "page_view")],
            customer_id=CUSTOMER_ID,
            user_profile=profile,
        )
        run_ctx = _make_run_context(ctx)

        result = await get_user_profile.on_invoke_tool(run_ctx, f'{{"customer_id": "{CUSTOMER_ID}"}}')
        parsed = json.loads(result)
        assert parsed["name"] == "Alice"


class TestGetCustomerInteractionsTool:
    @pytest.mark.asyncio
    async def test_returns_preloaded_interactions(self):
        from src.tools.event_analysis.get_customer_interactions import get_customer_interactions

        interactions = {"conversation_stage": "recommend", "current_product_id": "p1"}
        ctx = EventAnalysisContext(
            shop_name=SHOP,
            event_stream=[_make_event("evt_1", "page_view")],
            customer_id=CUSTOMER_ID,
            customer_interactions=interactions,
        )
        run_ctx = _make_run_context(ctx)

        result = await get_customer_interactions.on_invoke_tool(run_ctx, f'{{"customer_id": "{CUSTOMER_ID}"}}')
        parsed = json.loads(result)
        assert parsed["conversation_stage"] == "recommend"


class TestGetCustomerOutreachHistoryTool:
    """Test the SalesAgent tool that reads outreach history from the gateway."""

    @pytest.mark.asyncio
    async def test_returns_active_outreach_history(self):
        from src.agent_core.context import AgentContext
        from src.tools.get_customer_outreach_history import get_customer_outreach_history

        agent_ctx = AgentContext(shop_name=SHOP, customer_id=CUSTOMER_ID, customer_email=CUSTOMER_EMAIL)
        wrapper = MagicMock()
        wrapper.context = agent_ctx
        wrapper.tool_name = "test_tool"
        wrapper.run_config = None

        gateway_response = [
            {"action_id": "a1", "action_type": "email", "status": "sent",
             "action_content": {"to": CUSTOMER_EMAIL, "subject": "Come back!"}},
        ]
        with patch(
            "src.tools.get_customer_outreach_history.gateway_get_action_history",
            new=AsyncMock(return_value=gateway_response),
        ):
            result = await get_customer_outreach_history.on_invoke_tool(
                wrapper, f'{{"customer_id": "{CUSTOMER_ID}"}}',
            )

        parsed = json.loads(result)
        assert len(parsed) == 1
        assert parsed[0]["action_type"] == "email"

    @pytest.mark.asyncio
    async def test_filters_out_non_active_actions(self):
        from src.agent_core.context import AgentContext
        from src.tools.get_customer_outreach_history import get_customer_outreach_history

        agent_ctx = AgentContext(shop_name=SHOP, customer_id=CUSTOMER_ID, customer_email=CUSTOMER_EMAIL)
        wrapper = MagicMock()
        wrapper.context = agent_ctx
        wrapper.tool_name = "test_tool"
        wrapper.run_config = None

        # pending_approval should be filtered out; only approved/sent kept
        gateway_response = [
            {"action_id": "a1", "action_type": "email", "status": "pending_approval"},
            {"action_id": "a2", "action_type": "site_message", "status": "approved"},
        ]
        with patch(
            "src.tools.get_customer_outreach_history.gateway_get_action_history",
            new=AsyncMock(return_value=gateway_response),
        ):
            result = await get_customer_outreach_history.on_invoke_tool(
                wrapper, f'{{"customer_id": "{CUSTOMER_ID}"}}',
            )

        parsed = json.loads(result)
        assert len(parsed) == 1
        assert parsed[0]["status"] == "approved"

    @pytest.mark.asyncio
    async def test_no_customer_id_returns_note(self):
        from src.agent_core.context import AgentContext
        from src.tools.get_customer_outreach_history import get_customer_outreach_history

        agent_ctx = AgentContext(shop_name=SHOP)  # no customer_id/email
        wrapper = MagicMock()
        wrapper.context = agent_ctx
        wrapper.tool_name = "test_tool"
        wrapper.run_config = None

        result = await get_customer_outreach_history.on_invoke_tool(wrapper, '{"customer_id": null}')
        parsed = json.loads(result)
        assert "note" in parsed


# ── API Endpoint: /events/analyze (mocked agent) ─────────────────────────


class TestAnalyzeEventsEndpoint:
    """Unit tests for the /events/analyze route with a mocked agent run."""

    @pytest.mark.asyncio
    async def test_analyze_returns_action_when_should_act(self, monkeypatch):
        from src.api.event_routes import analyze_events
        from src.api.schemas import ConsumerEventStreamSchema

        output = EventAnalysisOutput(
            analysis_summary="High intent abandonment",
            should_act=True,
            action=ActionInput(
                action_type="email",
                action_content=EmailContent(to=CUSTOMER_EMAIL, subject="Come back!", body="You left items"),
                risk_level="low",
                trigger_events=["evt_1", "evt_2"],
            ),
        )

        fake_result = MagicMock()
        fake_result.final_output = output

        async def _fake_run(*args, **kwargs):
            return fake_result

        monkeypatch.setattr("src.api.event_routes.Runner.run", _fake_run)
        monkeypatch.setattr("src.api.event_routes._get_event_analysis_agent", lambda: MagicMock())

        req = ConsumerEventStreamSchema(
            shop_name=SHOP,
            customer_id=CUSTOMER_ID,
            customer_email=CUSTOMER_EMAIL,
            events=[
                {"event_id": "evt_1", "event_type": "add_to_cart", "timestamp": "2026-06-14T09:00:00Z", "payload": {}},
                {"event_id": "evt_2", "event_type": "checkout_abandoned", "timestamp": "2026-06-14T09:20:00Z", "payload": {}},
            ],
            stream_trigger="checkout_abandoned",
        )

        resp = await analyze_events(req)
        assert resp.shop_name == SHOP
        assert resp.action is not None
        assert resp.action.action_type == "email"
        assert resp.action.action_id == ""  # gateway fills
        assert resp.action.status == "pending_approval"  # gateway derives
        assert resp.action.trigger_events == ["evt_1", "evt_2"]
        assert resp.skipped_reason is None

    @pytest.mark.asyncio
    async def test_analyze_skips_when_should_not_act(self, monkeypatch):
        from src.api.event_routes import analyze_events
        from src.api.schemas import ConsumerEventStreamSchema

        output = EventAnalysisOutput(
            analysis_summary="Low intent browsing",
            should_act=False,
            skipped_reason="low_intent",
        )

        fake_result = MagicMock()
        fake_result.final_output = output

        async def _fake_run(*args, **kwargs):
            return fake_result

        monkeypatch.setattr("src.api.event_routes.Runner.run", _fake_run)
        monkeypatch.setattr("src.api.event_routes._get_event_analysis_agent", lambda: MagicMock())

        req = ConsumerEventStreamSchema(
            shop_name=SHOP,
            customer_id=CUSTOMER_ID,
            events=[
                {"event_id": "evt_1", "event_type": "page_view", "timestamp": "2026-06-14T08:00:00Z", "payload": {}},
            ],
            stream_trigger="session_end",
        )

        resp = await analyze_events(req)
        assert resp.action is None
        assert resp.skipped_reason == "low_intent"

    @pytest.mark.asyncio
    async def test_analyze_empty_events_raises_400(self):
        from fastapi import HTTPException

        from src.api.event_routes import analyze_events
        from src.api.schemas import ConsumerEventStreamSchema

        req = ConsumerEventStreamSchema(shop_name=SHOP, customer_id=CUSTOMER_ID, events=[])
        with pytest.raises(HTTPException) as exc:
            await analyze_events(req)
        assert exc.value.status_code == 400

    @pytest.mark.asyncio
    async def test_analyze_defensive_clears_action_when_should_not_act(self, monkeypatch):
        """If agent wrongly returns action with should_act=false, route must clear it."""
        from src.api.event_routes import analyze_events
        from src.api.schemas import ConsumerEventStreamSchema

        output = EventAnalysisOutput(
            analysis_summary="Skip",
            should_act=False,
            action=ActionInput(
                action_type="email",
                action_content=EmailContent(to="x@y.com", subject="s", body="b"),
                risk_level="low",
            ),
            skipped_reason="low_intent",
        )

        fake_result = MagicMock()
        fake_result.final_output = output

        async def _fake_run(*args, **kwargs):
            return fake_result

        monkeypatch.setattr("src.api.event_routes.Runner.run", _fake_run)
        monkeypatch.setattr("src.api.event_routes._get_event_analysis_agent", lambda: MagicMock())

        req = ConsumerEventStreamSchema(
            shop_name=SHOP,
            customer_id=CUSTOMER_ID,
            events=[{"event_id": "evt_1", "event_type": "page_view", "timestamp": "2026-06-14T08:00:00Z", "payload": {}}],
        )

        resp = await analyze_events(req)
        assert resp.action is None  # defensive clear
        assert resp.skipped_reason == "low_intent"


# ── E2E: Full Flow Against Running Server ────────────────────────────────


@pytest.mark.e2e
class TestEventAnalysisE2E:
    """End-to-end tests against a running server at localhost:9876.

    Run with: pytest -m e2e
    These tests call the real LLM and exercise the full pipeline.
    """

    BASE = "http://localhost:9876"

    @pytest.mark.asyncio
    async def test_high_intent_checkout_abandonment_triggers_email(self):
        """高意图弃购 → 生成弃购挽回 Email 决策"""
        import httpx

        payload = {
            "shop_name": SHOP,
            "customer_id": "e2e_cust_001",
            "customer_email": "e2e_001@test.com",
            "stream_trigger": "checkout_abandoned",
            "events": [
                {"event_id": "e2e_evt_001", "event_type": "product_view", "timestamp": "2026-06-14T09:00:00Z",
                 "payload": {"product_id": "gid://shopify/Product/12345", "title": "Wireless Headphones", "price": 89.99}},
                {"event_id": "e2e_evt_002", "event_type": "add_to_cart", "timestamp": "2026-06-14T09:05:00Z",
                 "payload": {"product_id": "gid://shopify/Product/12345", "quantity": 1, "price": 89.99}},
                {"event_id": "e2e_evt_003", "event_type": "checkout_started", "timestamp": "2026-06-14T09:10:00Z",
                 "payload": {"cart_id": "cart_e2e_1", "total": 89.99}},
                {"event_id": "e2e_evt_004", "event_type": "checkout_abandoned", "timestamp": "2026-06-14T09:20:00Z",
                 "payload": {"cart_id": "cart_e2e_1", "abandon_duration": 600}},
            ],
        }

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{self.BASE}/events/analyze", json=payload)

        assert resp.status_code == 200
        data = resp.json()
        assert data["action"] is not None, f"Expected action but got: {data}"
        assert data["action"]["action_type"] == "email"
        assert data["action"]["risk_level"] == "low"
        # action_id is "" from agent; gateway fills when called via gateway route
        assert "Wireless Headphones" in data["action"]["action_content"].get("body", "")
        assert data["skipped_reason"] is None

    @pytest.mark.asyncio
    async def test_low_intent_browsing_skips(self):
        """低意图浏览 — 仅 1 个 page_view 不触发动作"""
        import httpx

        payload = {
            "shop_name": SHOP,
            "customer_id": "e2e_cust_003_low_intent",
            "customer_email": "e2e_003_low_intent@test.com",
            "stream_trigger": "session_end",
            "events": [
                {"event_id": "e2e_evt_020", "event_type": "page_view", "timestamp": "2026-06-14T08:00:00Z",
                 "payload": {"url": "/collections/all", "duration": 5}},
            ],
        }

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{self.BASE}/events/analyze", json=payload)

        assert resp.status_code == 200
        data = resp.json()
        assert data["action"] is None
        assert data["skipped_reason"] is not None

    @pytest.mark.asyncio
    async def test_repeated_product_view_triggers_outreach(self):
        """犹豫期 — 同商品 3 次查看触发触达"""
        import httpx

        payload = {
            "shop_name": SHOP,
            "customer_id": "e2e_cust_004",
            "customer_email": "e2e_004@test.com",
            "stream_trigger": "product_repeat_view",
            "events": [
                {"event_id": "e2e_evt_030", "event_type": "product_view", "timestamp": "2026-06-14T09:00:00Z",
                 "payload": {"product_id": "gid://shopify/Product/99999", "title": "Leather Backpack", "price": 129.00}},
                {"event_id": "e2e_evt_031", "event_type": "product_view", "timestamp": "2026-06-14T09:15:00Z",
                 "payload": {"product_id": "gid://shopify/Product/99999", "title": "Leather Backpack", "price": 129.00}},
                {"event_id": "e2e_evt_032", "event_type": "product_view", "timestamp": "2026-06-14T09:30:00Z",
                 "payload": {"product_id": "gid://shopify/Product/99999", "title": "Leather Backpack", "price": 129.00}},
            ],
        }

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{self.BASE}/events/analyze", json=payload)

        assert resp.status_code == 200
        data = resp.json()
        assert data["action"] is not None, f"Expected action for repeated view but got: {data}"
        assert data["action"]["action_type"] in ("email", "site_message")

    @pytest.mark.asyncio
    async def test_empty_event_stream_returns_400(self):
        """空事件流返回 400"""
        import httpx

        payload = {
            "shop_name": SHOP,
            "customer_id": "e2e_cust_007",
            "events": [],
        }

        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(f"{self.BASE}/events/analyze", json=payload)

        assert resp.status_code == 400
