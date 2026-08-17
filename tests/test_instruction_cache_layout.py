"""Verify cache-friendly instruction layout for SalesAgent / ServiceAgent.

Goal: the byte-stable prefix (everything except per-turn dynamic fields) must
be identical across turns within the same session, so that prompt caching
(Gemini implicit, OpenAI/Anthropic explicit) can reuse it.

These tests guard against accidental regression — e.g. someone re-injects
`profile` into the middle of the instructions, which would invalidate the
cached prefix on every turn.

Note: `conversation_stage` is intentionally NOT injected into the prompt —
the agent derives the stage from conversation history (stages can move
backward in real shopping flows). Only `user_profile` and `initial_intent`
appear in the dynamic suffix.
"""
from __future__ import annotations

from agents import Agent
from src.agent_core.context import AgentContext
from src.agent_core.sales_agent import sales_agent_instructions
from src.agent_core.service_agent import service_agent_instructions
from src.external.shop_settings import ShopSettings

# ── Helpers ─────────────────────────────────────────────────────────────────


class _CtxWrapper:
    """Minimal stand-in for RunContextWrapper[AgentContext]."""

    def __init__(self, ctx: AgentContext):
        self.context = ctx
        self.usage = None


def _make_shop_settings() -> ShopSettings:
    return ShopSettings(
        persona="You are a friendly outdoor-gear shopping assistant.",
        communication_style="Casual and energetic.",
        preset_questions=[
            {"question": "What is your return policy?", "answer": "30 days, unused."},
            {"question": "Do you ship internationally?", "answer": "Yes, worldwide."},
        ],
    )


def _make_sales_ctx(stage: str, profile: dict | None = None, initial_intent: str | None = None) -> _CtxWrapper:
    ctx = AgentContext(
        shop_name="test-shop",
        product_lang="en",
        shop_settings=_make_shop_settings(),
        conversation_stage=stage,
        user_profile=profile or {},
        initial_intent=initial_intent,
        reply_lang="en",
    )
    return _CtxWrapper(ctx)


def _make_service_ctx(profile: dict | None = None, order_id: str | None = None) -> _CtxWrapper:
    ctx = AgentContext(
        shop_name="test-shop",
        product_lang="en",
        shop_settings=_make_shop_settings(),
        user_profile=profile or {},
        order_id=order_id,
        reply_lang="en",
    )
    return _CtxWrapper(ctx)


# ── SalesAgent: prefix stability across turns ───────────────────────────────


class TestSalesAgentInstructionCacheLayout:
    def test_prefix_stable_across_stages(self):
        """conversation_stage is not injected, so changing it has no effect on the prompt at all."""
        wrapper_a = _make_sales_ctx(stage="greeting")
        wrapper_b = _make_sales_ctx(stage="purchase")
        wrapper_c = _make_sales_ctx(stage="compare")

        instr_a = sales_agent_instructions(wrapper_a, Agent(name="x"))
        instr_b = sales_agent_instructions(wrapper_b, Agent(name="x"))
        instr_c = sales_agent_instructions(wrapper_c, Agent(name="x"))

        assert instr_a == instr_b == instr_c, (
            "conversation_stage should not appear in instructions at all."
        )
        assert "## Current Stage" not in instr_a

    def test_prefix_stable_across_profile_changes(self):
        """Changing user_profile must NOT change the instruction prefix."""
        wrapper_a = _make_sales_ctx(stage="search", profile={})
        wrapper_b = _make_sales_ctx(stage="search", profile={"style": "minimalist", "budget": 100})

        instr_a = sales_agent_instructions(wrapper_a, Agent(name="x"))
        instr_b = sales_agent_instructions(wrapper_b, Agent(name="x"))

        marker = "## User Profile:"
        assert instr_a.split(marker)[0] == instr_b.split(marker)[0]

    def test_prefix_stable_across_initial_intent_changes(self):
        """Changing initial_intent must NOT change the instruction prefix."""
        wrapper_a = _make_sales_ctx(stage="search", initial_intent=None)
        wrapper_b = _make_sales_ctx(stage="search", initial_intent="shopping")

        instr_a = sales_agent_instructions(wrapper_a, Agent(name="x"))
        instr_b = sales_agent_instructions(wrapper_b, Agent(name="x"))

        marker = "## User Profile:"
        assert instr_a.split(marker)[0] == instr_b.split(marker)[0]

    def test_dynamic_suffix_contains_changing_fields(self):
        """The dynamic suffix MUST contain profile / initial_intent (stage is intentionally excluded)."""
        wrapper = _make_sales_ctx(
            stage="recommend",
            profile={"style": "outdoor"},
            initial_intent="shopping",
        )
        instr = sales_agent_instructions(wrapper, Agent(name="x"))

        assert "## Current Stage" not in instr
        assert "## User Profile: " in instr
        assert "## Initial Intent: shopping" in instr

    def test_prefix_stable_across_sessions_with_same_shop(self):
        """Same shop_settings + reply_lang + product_lang → identical prefix."""
        wrapper_a = _make_sales_ctx(stage="greeting")
        wrapper_b = _make_sales_ctx(stage="purchase")

        instr_a = sales_agent_instructions(wrapper_a, Agent(name="x"))
        instr_b = sales_agent_instructions(wrapper_b, Agent(name="x"))

        marker = "## User Profile:"
        assert instr_a.split(marker)[0] == instr_b.split(marker)[0]

    def test_prefix_changes_when_shop_settings_change(self):
        """Different shop_settings → different prefix (sanity check)."""
        wrapper_a = _make_sales_ctx(stage="greeting")

        ctx_b = AgentContext(
            shop_name="other-shop",
            product_lang="zh",
            shop_settings=ShopSettings(
                persona="You are a completely different assistant.",
                communication_style=None,
                preset_questions=None,
            ),
            conversation_stage="greeting",
            reply_lang="zh",
        )
        wrapper_b = _CtxWrapper(ctx_b)

        instr_a = sales_agent_instructions(wrapper_a, Agent(name="x"))
        instr_b = sales_agent_instructions(wrapper_b, Agent(name="x"))

        marker = "## User Profile:"
        assert instr_a.split(marker)[0] != instr_b.split(marker)[0]


# ── ServiceAgent: prefix stability across turns ─────────────────────────────


class TestServiceAgentInstructionCacheLayout:
    def test_prefix_stable_across_profile_and_order(self):
        """Changing profile / order_id must NOT change the instruction prefix."""
        wrapper_a = _make_service_ctx(profile={}, order_id=None)
        wrapper_b = _make_service_ctx(profile={"name": "Alice"}, order_id="#1004")
        wrapper_c = _make_service_ctx(profile={"name": "Bob", "email": "b@x.com"}, order_id="#1005")

        instr_a = service_agent_instructions(wrapper_a, Agent(name="x"))
        instr_b = service_agent_instructions(wrapper_b, Agent(name="x"))
        instr_c = service_agent_instructions(wrapper_c, Agent(name="x"))

        marker = "## User Profile:"
        prefix_a = instr_a.split(marker)[0]
        prefix_b = instr_b.split(marker)[0]
        prefix_c = instr_c.split(marker)[0]

        assert prefix_a == prefix_b == prefix_c, (
            "ServiceAgent instruction prefix differs across profile/order_id — prompt cache will miss."
        )

    def test_dynamic_suffix_contains_changing_fields(self):
        """The dynamic suffix MUST contain profile / order_id."""
        wrapper = _make_service_ctx(profile={"name": "Alice"}, order_id="#1004")
        instr = service_agent_instructions(wrapper, Agent(name="x"))

        assert "## User Profile: " in instr
        assert "## Order ID (if known): #1004" in instr


# ── Static-block extraction sanity ──────────────────────────────────────────


class TestStaticBlockExtraction:
    def test_sales_static_rules_template_is_module_level(self):
        from src.agent_core.sales_agent import _SALES_STATIC_RULES_TEMPLATE
        assert "{product_lang_name}" in _SALES_STATIC_RULES_TEMPLATE
        assert "{reply_lang_directive}" in _SALES_STATIC_RULES_TEMPLATE

    def test_service_static_rules_template_is_module_level(self):
        from src.agent_core.service_agent import _SERVICE_STATIC_RULES_TEMPLATE
        assert "{reply_lang_directive}" in _SERVICE_STATIC_RULES_TEMPLATE

    def test_lang_name_map_is_module_level(self):
        from src.agent_core.sales_agent import _LANG_NAME_MAP as sales_map
        from src.agent_core.service_agent import _LANG_NAME_MAP as service_map
        assert sales_map == service_map
        assert sales_map["en"] == "English"
        assert sales_map["zh"] == "Chinese (中文)"
