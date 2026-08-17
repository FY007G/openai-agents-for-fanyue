"""Tests for IntentRouter — regex routing with shopping default + LLM classifier."""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agent_core.router import IntentRouter, RouterResult, _classify_with_llm


class TestPreRoute:
    """Regex-only routing tests (unchanged behavior)."""

    def setup_method(self):
        self.router = IntentRouter()

    def test_shopping_looking_for(self):
        result = self.router.route("I'm looking for a red dress")
        assert result.intent == "shopping"
        assert result.confidence >= 0.9

    def test_shopping_searching_for(self):
        result = self.router.route("searching for phone cases")
        assert result.intent == "shopping"

    def test_shopping_show_me(self):
        result = self.router.route("show me your best sellers")
        assert result.intent == "shopping"

    def test_shopping_best_seller(self):
        result = self.router.route("What are your bestsellers?")
        assert result.intent == "shopping"

    def test_shopping_chinese(self):
        result = self.router.route("我想买手机壳")
        assert result.intent == "shopping"

    def test_service_order_status(self):
        result = self.router.route("Where is my order?")
        assert result is not None
        assert result.intent == "service"

    def test_service_return(self):
        result = self.router.route("I want to return this")
        assert result.intent == "service"

    def test_service_refund_only(self):
        """'refund' alone should trigger service intent."""
        result = self.router.route("refund my order")
        assert result.intent == "service"

    def test_service_shipping_status(self):
        result = self.router.route("What's the shipping status?")
        assert result.intent == "service"

    def test_service_return_policy(self):
        result = self.router.route("What is the return policy?")
        assert result.intent == "service"

    def test_no_match_defaults_shopping(self):
        """When no regex match, default to shopping."""
        result = self.router.route("Hello there")
        assert result.intent == "shopping"
        assert result.confidence == 0.5

    def test_no_match_generic(self):
        result = self.router.route("What's up?")
        assert result.intent == "shopping"
        assert result.confidence == 0.5

    def test_shopping_in_stock(self):
        result = self.router.route("Is this in stock?")
        assert result.intent == "shopping"

    def test_service_return_chinese(self):
        result = self.router.route("我要退货")
        assert result.intent == "service"


class TestRouteWithLlm:
    """Tests for route_with_llm — 2-stage routing with LLM classifier."""

    def setup_method(self):
        self.router = IntentRouter()

    @pytest.mark.asyncio
    async def test_regex_match_skips_llm(self):
        """Regex match with high confidence should return immediately without LLM call."""
        with patch("src.agent_core.router._classify_with_llm", new_callable=AsyncMock) as mock_llm:
            result = await self.router.route_with_llm("I'm looking for a red dress")

            assert result.intent == "shopping"
            assert result.confidence >= 0.9
            mock_llm.assert_not_called()

    @pytest.mark.asyncio
    async def test_regex_no_match_calls_llm(self):
        """Regex miss should trigger LLM classifier."""
        mock_llm_result = RouterResult(intent="shopping", confidence=0.8)
        with patch("src.agent_core.router._classify_with_llm", new_callable=AsyncMock, return_value=mock_llm_result) as mock_llm:
            result = await self.router.route_with_llm("Hello there")

            mock_llm.assert_called_once()
            assert result.intent == "shopping"
            assert result.confidence == 0.8

    @pytest.mark.asyncio
    async def test_off_topic_high_confidence(self):
        """LLM classifies as off_topic with high confidence → off_topic result with response."""
        mock_llm_result = RouterResult(
            intent="off_topic",
            confidence=0.9,
            off_topic_response="I'm a shopping assistant! How can I help you find something?",
        )
        with patch("src.agent_core.router._classify_with_llm", new_callable=AsyncMock, return_value=mock_llm_result):
            result = await self.router.route_with_llm("What's the weather today?")

            assert result.intent == "off_topic"
            assert result.off_topic_response is not None
            assert "shopping" in result.off_topic_response.lower() or "help" in result.off_topic_response.lower()

    @pytest.mark.asyncio
    async def test_off_topic_low_confidence_fallback(self):
        """LLM classifies as off_topic with low confidence → fallback to shopping."""
        # _classify_with_llm itself applies the confidence threshold,
        # so we test by returning a shopping result (which is what the real code does)
        mock_llm_result = RouterResult(intent="shopping", confidence=0.5)
        with patch("src.agent_core.router._classify_with_llm", new_callable=AsyncMock, return_value=mock_llm_result):
            result = await self.router.route_with_llm("Hmm not sure what to ask")

            assert result.intent == "shopping"
            assert result.off_topic_response is None

    @pytest.mark.asyncio
    async def test_llm_failure_fallback(self):
        """LLM call fails → fallback to regex-only result (shopping default)."""
        with patch("src.agent_core.router._classify_with_llm", new_callable=AsyncMock, return_value=None):
            result = await self.router.route_with_llm("Something unclear")

            assert result.intent == "shopping"
            assert result.confidence == 0.5

    @pytest.mark.asyncio
    async def test_service_classification(self):
        """LLM classifies as service → RouterResult with service intent."""
        mock_llm_result = RouterResult(intent="service", confidence=0.85)
        with patch("src.agent_core.router._classify_with_llm", new_callable=AsyncMock, return_value=mock_llm_result):
            result = await self.router.route_with_llm("My package hasn't arrived")

            assert result.intent == "service"


class TestClassifyWithLlm:
    """Tests for _classify_with_llm helper — LLM call + JSON parsing."""

    @pytest.mark.asyncio
    async def test_valid_json_off_topic(self):
        """LLM returns valid JSON with off_topic intent."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "off_topic",
            "confidence": 0.92,
            "response": "I'm a shopping assistant! How can I help you?",
        })

        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("Tell me a joke", None, None)

            assert result is not None
            assert result.intent == "off_topic"
            assert result.confidence == 0.92
            assert result.off_topic_response == "I'm a shopping assistant! How can I help you?"

    @pytest.mark.asyncio
    async def test_valid_json_shopping(self):
        """LLM returns valid JSON with shopping intent → no off_topic_response."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping",
            "confidence": 0.88,
            "response": "",
        })

        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("Do you have jackets?", None, None)

            assert result is not None
            assert result.intent == "shopping"
            assert result.off_topic_response is None

    @pytest.mark.asyncio
    async def test_invalid_json_returns_none(self):
        """LLM returns invalid JSON → returns None (caller falls back)."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "This is not JSON"

        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("Hello", None, None)

            assert result is None

    @pytest.mark.asyncio
    async def test_llm_exception_returns_none(self):
        """LLM call raises exception → returns None."""
        with patch("litellm.acompletion", new_callable=AsyncMock, side_effect=Exception("API error")):
            result = await _classify_with_llm("Hello", None, None)

            assert result is None

    @pytest.mark.asyncio
    async def test_json_with_code_fences(self):
        """LLM wraps JSON in markdown code fences → should still parse."""
        raw_content = '```json\n{"intent": "off_topic", "confidence": 0.9, "response": "I help with shopping!"}\n```'
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = raw_content

        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("What's the weather?", None, None)

            assert result is not None
            assert result.intent == "off_topic"

    @pytest.mark.asyncio
    async def test_off_topic_low_confidence_falls_back_to_shopping(self):
        """LLM returns off_topic with confidence below threshold → fallback to shopping."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "off_topic",
            "confidence": 0.6,
            "response": "I'm a shopping assistant!",
        })

        mock_config = MagicMock()
        mock_config.LLM_PRIMARY_MODEL = "test-model"
        mock_config.LLM_PRIMARY_API_KEY = ""
        mock_config.LLM_PRIMARY_API_BASE = ""
        mock_config.ROUTER_LLM_OFF_TOPIC_CONFIDENCE = 0.85

        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response), \
             patch.dict("sys.modules", {"src.config": mock_config}), \
             patch("src.config", mock_config, create=True):
            # _classify_with_llm imports config lazily, so patch it at import time
            import src.agent_core.router as router_mod
            with patch.object(router_mod, "_classify_with_llm", wraps=_classify_with_llm):
                # Simulate by calling _classify_with_llm with patched config
                with patch("src.config", mock_config):
                    result = await _classify_with_llm("Hmm", None, None)

        assert result is not None
        assert result.intent == "shopping"
        assert result.confidence == 0.5


class TestReplyLangParsing:
    """Tests for reply_lang detection emitted by the LLM classifier."""

    @pytest.mark.asyncio
    async def test_reply_lang_de_parsed(self):
        """LLM returns reply_lang='de' → RouterResult.reply_lang='de'."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping",
            "confidence": 0.9,
            "reply_lang": "de",
            "response": "",
        })
        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("Wie ist der navee", None, None)

        assert result is not None
        assert result.reply_lang == "de"

    @pytest.mark.asyncio
    async def test_reply_lang_null_when_missing(self):
        """LLM omits reply_lang → RouterResult.reply_lang=None."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping",
            "confidence": 0.9,
            "response": "",
        })
        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("navee g5 max", None, None)

        assert result is not None
        assert result.reply_lang is None

    @pytest.mark.asyncio
    async def test_reply_lang_null_when_explicit_null(self):
        """LLM returns reply_lang=null → RouterResult.reply_lang=None."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping",
            "confidence": 0.9,
            "reply_lang": None,
            "response": "",
        })
        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("ok", None, None)

        assert result is not None
        assert result.reply_lang is None

    @pytest.mark.asyncio
    async def test_reply_lang_unsupported_code_ignored(self):
        """LLM returns an out-of-whitelist code → reply_lang=None."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping",
            "confidence": 0.9,
            "reply_lang": "xx",
            "response": "",
        })
        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("hello", None, None)

        assert result is not None
        assert result.reply_lang is None

    @pytest.mark.asyncio
    async def test_reply_lang_uppercase_normalized(self):
        """LLM returns 'DE' → normalized to 'de'."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping",
            "confidence": 0.9,
            "reply_lang": "DE",
            "response": "",
        })
        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=mock_response):
            result = await _classify_with_llm("Ich meine den navee g5 max", None, None)

        assert result is not None
        assert result.reply_lang == "de"

    @pytest.mark.asyncio
    async def test_reply_lang_not_set_on_regex_path(self):
        """Regex-matched result has no LLM call → reply_lang stays None."""
        router = IntentRouter()
        result = await router.route_with_llm("I'm looking for a red dress")
        assert result.method == "regex"
        assert result.reply_lang is None


class TestPrevReplyLangInjection:
    """Tests that prev_reply_lang is injected into the prompt as the off_topic
    response language fallback when reply_lang is null."""

    @pytest.mark.asyncio
    async def test_prev_reply_lang_injected_into_prompt(self):
        """When prev_reply_lang is provided, the prompt tells the LLM to fall back to it."""
        captured = {}

        async def _capture(*args, **kwargs):
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = json.dumps({
                "intent": "off_topic",
                "confidence": 0.9,
                "reply_lang": None,
                "response": "Ich helfe dir gerne beim Einkaufen!",
            })
            captured["messages"] = kwargs.get("messages")
            return mock_response

        with patch("litellm.acompletion", new_callable=AsyncMock, side_effect=_capture):
            await _classify_with_llm("wie wird das wetter", None, "de")

        system_prompt = captured["messages"][0]["content"]
        assert "the previous conversation language (de)" in system_prompt
        assert "English" not in system_prompt

    @pytest.mark.asyncio
    async def test_no_prev_reply_lang_uses_llm_decide_instruction(self):
        """When prev_reply_lang is None, the prompt tells the LLM to decide based on message."""
        captured = {}

        async def _capture(*args, **kwargs):
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = json.dumps({
                "intent": "off_topic",
                "confidence": 0.9,
                "reply_lang": None,
                "response": "How can I help?",
            })
            captured["messages"] = kwargs.get("messages")
            return mock_response

        with patch("litellm.acompletion", new_callable=AsyncMock, side_effect=_capture):
            await _classify_with_llm("weather", None, None)

        system_prompt = captured["messages"][0]["content"]
        assert "the most appropriate language based on the user's message" in system_prompt
        assert "previous conversation language" not in system_prompt


class TestRouterModelSelection:
    """Tests that _classify_with_llm picks LLM_ROUTER_MODEL when set,
    falls back to LLM_PRIMARY_MODEL otherwise, and emits the right
    thinking-disable extra_body per provider."""

    @pytest.mark.asyncio
    async def test_deepseek_router_model_disables_thinking(self):
        from src import config

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping", "confidence": 0.9, "response": "",
        })
        captured = {}

        async def _capture(*args, **kwargs):
            captured["model"] = kwargs.get("model")
            captured["extra_body"] = kwargs.get("extra_body")
            return mock_response

        original_model = config.LLM_ROUTER_MODEL
        original_disable = config.LLM_ROUTER_DISABLE_THINKING
        try:
            config.LLM_ROUTER_MODEL = "deepseek/deepseek-v4-flash"
            config.LLM_ROUTER_DISABLE_THINKING = True
            with patch("litellm.acompletion", new_callable=AsyncMock, side_effect=_capture):
                await _classify_with_llm("Do you have jackets?", None, None)
        finally:
            config.LLM_ROUTER_MODEL = original_model
            config.LLM_ROUTER_DISABLE_THINKING = original_disable

        assert captured["model"] == "deepseek/deepseek-v4-flash"
        assert captured["extra_body"] == {"thinking": {"type": "disabled"}}

    @pytest.mark.asyncio
    async def test_siliconflow_router_model_has_no_thinking_extra_body(self):
        from src import config

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping", "confidence": 0.9, "response": "",
        })
        captured = {}

        async def _capture(*args, **kwargs):
            captured["model"] = kwargs.get("model")
            captured["extra_body"] = kwargs.get("extra_body")
            return mock_response

        original = config.LLM_ROUTER_MODEL
        try:
            # SiliconFlow 走 openai/ provider，不发 deepseek 专属 thinking 字段
            config.LLM_ROUTER_MODEL = "openai/deepseek-ai/DeepSeek-V4-Flash"
            with patch("litellm.acompletion", new_callable=AsyncMock, side_effect=_capture):
                await _classify_with_llm("Do you have jackets?", None, None)
        finally:
            config.LLM_ROUTER_MODEL = original

        assert captured["model"] == "openai/deepseek-ai/DeepSeek-V4-Flash"
        assert captured["extra_body"] is None

    @pytest.mark.asyncio
    async def test_deepseek_thinking_disabled_flag_respected(self):
        from src import config

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping", "confidence": 0.9, "response": "",
        })
        captured = {}

        async def _capture(*args, **kwargs):
            captured["extra_body"] = kwargs.get("extra_body")
            return mock_response

        original_model = config.LLM_ROUTER_MODEL
        original_disable = config.LLM_ROUTER_DISABLE_THINKING
        try:
            config.LLM_ROUTER_MODEL = "deepseek/deepseek-v4-flash"
            config.LLM_ROUTER_DISABLE_THINKING = False
            with patch("litellm.acompletion", new_callable=AsyncMock, side_effect=_capture):
                await _classify_with_llm("Do you have jackets?", None, None)
        finally:
            config.LLM_ROUTER_MODEL = original_model
            config.LLM_ROUTER_DISABLE_THINKING = original_disable

        assert captured["extra_body"] is None

    @pytest.mark.asyncio
    async def test_falls_back_to_primary_when_router_model_unset(self):
        from src import config

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = json.dumps({
            "intent": "shopping", "confidence": 0.9, "response": "",
        })
        captured = {}

        async def _capture(*args, **kwargs):
            captured["model"] = kwargs.get("model")
            return mock_response

        original_router = config.LLM_ROUTER_MODEL
        original_primary = config.LLM_PRIMARY_MODEL
        try:
            config.LLM_ROUTER_MODEL = ""
            config.LLM_PRIMARY_MODEL = "gemini/gemini-3.5-flash"
            with patch("litellm.acompletion", new_callable=AsyncMock, side_effect=_capture):
                await _classify_with_llm("Do you have jackets?", None, None)
        finally:
            config.LLM_ROUTER_MODEL = original_router
            config.LLM_PRIMARY_MODEL = original_primary

        assert captured["model"] == "gemini/gemini-3.5-flash"
