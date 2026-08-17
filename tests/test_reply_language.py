"""Tests for reply language strategy — detection, decision logic, instruction injection."""

from src.agent_core.context import AgentContext
from src.agent_core.router import RouterResult
from src.external.lang import SUPPORTED_LANG_CODES, detect_language, is_ambiguous_language_input

# ── 1. Language detection ──────────────────────────────────────────────────


class TestDetectLanguage:
    def test_chinese_high_confidence(self):
        lang, conf = detect_language("你好我想买一个背包")
        assert lang == "zh"
        assert conf >= 0.5

    def test_english_high_confidence(self):
        lang, conf = detect_language("I want to buy a waterproof jacket for hiking")
        assert lang == "en"
        assert conf >= 0.3

    def test_short_text_returns_default(self):
        lang, conf = detect_language("")
        assert lang == "en"
        assert conf == 0.0

    def test_numeric_only_returns_default(self):
        lang, conf = detect_language("12345")
        assert lang == "en"
        assert conf == 0.0


# ── 1.5. Ambiguous language input ────────────────────────────────────────


class TestIsAmbiguousLanguageInput:
    def test_ok_is_ambiguous(self):
        assert is_ambiguous_language_input("ok") is True

    def test_OK_is_ambiguous(self):
        assert is_ambiguous_language_input("OK") is True

    def test_okey_is_ambiguous(self):
        assert is_ambiguous_language_input("okey") is True

    def test_yes_is_ambiguous(self):
        assert is_ambiguous_language_input("yes") is True

    def test_empty_is_ambiguous(self):
        assert is_ambiguous_language_input("") is True

    def test_long_english_not_ambiguous(self):
        assert is_ambiguous_language_input("I want to buy a bag") is False

    def test_cjk_not_ambiguous(self):
        assert is_ambiguous_language_input("好的") is False

    def test_mixed_cjk_not_ambiguous(self):
        assert is_ambiguous_language_input("ok好的") is False

    def test_model_number_string_is_ambiguous(self):
        # Regression: "Navee N65i II" was misdetected as Dutch by lingua and
        # overrode the prior German conversation language. The model-number
        # token must be stripped so the remaining 7 natural letters fall below
        # the trust threshold.
        assert is_ambiguous_language_input("Navee N65i II") is True

    def test_scooter_model_is_ambiguous(self):
        for s in ("GT3 Max", "F2 Pro", "ZT3 Pro"):
            assert is_ambiguous_language_input(s) is True

    def test_natural_sentence_with_digit_not_ambiguous(self):
        # A digit embedded in a natural-language sentence (not a model number)
        # leaves enough natural letters to trust lingua.
        assert is_ambiguous_language_input("Ich will 2 Stück") is False


# ── 3. SUPPORTED_LANG_CODES whitelist ─────────────────────────────────────


class TestSupportedLangCodes:
    def test_common_codes_present(self):
        for code in ("en", "zh", "de", "nl", "es", "fr", "ja", "ko", "pt", "ru", "ar", "it"):
            assert code in SUPPORTED_LANG_CODES

    def test_unsupported_code_absent(self):
        assert "xx" not in SUPPORTED_LANG_CODES

    def test_router_result_accepts_whitelisted_lang(self):
        r = RouterResult(intent="shopping", confidence=0.9, reply_lang="de")
        assert r.reply_lang == "de"

    def test_router_result_accepts_none_lang(self):
        r = RouterResult(intent="shopping", confidence=0.9, reply_lang=None)
        assert r.reply_lang is None


# ── 4. AgentContext.reply_lang field ──────────────────────────────────────


class TestAgentContextReplyLang:
    def test_default_is_none(self):
        ctx = AgentContext()
        assert ctx.reply_lang is None

    def test_set_reply_lang(self):
        ctx = AgentContext(reply_lang="zh")
        assert ctx.reply_lang == "zh"

    def test_serialization_roundtrip(self):
        ctx = AgentContext(reply_lang="zh", product_lang="zh", shop_name="test-shop")
        data = ctx.model_dump()
        restored = AgentContext(**data)
        assert restored.reply_lang == "zh"
        assert restored.product_lang == "zh"

    def test_reply_lang_cleared(self):
        ctx = AgentContext(reply_lang="zh")
        ctx.reply_lang = None
        assert ctx.reply_lang is None


# ── 5. Agent instruction injection ────────────────────────────────────────


class _MockWrapper:
    def __init__(self, ctx: AgentContext):
        self.context = ctx


class TestSalesAgentInstructions:
    def test_reply_lang_zh_injected(self):
        from src.agent_core.sales_agent import sales_agent_instructions

        ctx = AgentContext(reply_lang="zh", product_lang="zh", shop_name="test-shop")
        result = sales_agent_instructions(_MockWrapper(ctx), None)
        assert "You MUST reply in Chinese" in result

    def test_reply_lang_en_injected(self):
        from src.agent_core.sales_agent import sales_agent_instructions

        ctx = AgentContext(reply_lang="en", product_lang="en", shop_name="test-shop")
        result = sales_agent_instructions(_MockWrapper(ctx), None)
        assert "You MUST reply in English" in result

    def test_reply_lang_none_no_directive(self):
        from src.agent_core.sales_agent import sales_agent_instructions

        ctx = AgentContext(reply_lang=None, product_lang="en", shop_name="test-shop")
        result = sales_agent_instructions(_MockWrapper(ctx), None)
        assert "You MUST reply" not in result

    def test_reply_lang_ja_injected(self):
        from src.agent_core.sales_agent import sales_agent_instructions

        ctx = AgentContext(reply_lang="ja", product_lang="ja", shop_name="test-shop")
        result = sales_agent_instructions(_MockWrapper(ctx), None)
        assert "Japanese" in result


class TestServiceAgentInstructions:
    def test_reply_lang_zh_injected(self):
        from src.agent_core.service_agent import service_agent_instructions

        ctx = AgentContext(reply_lang="zh", shop_name="test-shop")
        result = service_agent_instructions(_MockWrapper(ctx), None)
        assert "You MUST reply in Chinese" in result

    def test_reply_lang_none_no_directive(self):
        from src.agent_core.service_agent import service_agent_instructions

        ctx = AgentContext(reply_lang=None, shop_name="test-shop")
        result = service_agent_instructions(_MockWrapper(ctx), None)
        assert "You MUST reply" not in result


# ── 6. add_to_cart event includes reply_lang ──────────────────────────────


class TestAddToCartEventReplyLang:
    def test_intent_structure_with_reply_lang(self):
        """Verify ui_add_to_cart item format matches the SSE event structure."""
        ctx = AgentContext(reply_lang="zh", shop_name="test-shop")
        ctx.ui_add_to_cart.append({
            "product_id": "gid://shopify/Product/123",
            "selected_variant_id": "gid://shopify/ProductVariant/456",
            "quantity": 1,
        })

        # Verify the intent is stored correctly
        assert len(ctx.ui_add_to_cart) == 1
        intent = ctx.ui_add_to_cart[0]
        assert intent["product_id"] == "gid://shopify/Product/123"

        # Verify reply_lang is accessible from context for SSE emission
        assert ctx.reply_lang == "zh"

    def test_reply_lang_none_in_context(self):
        """When reply_lang is None, SSE should emit None for that field."""
        ctx = AgentContext(reply_lang=None, shop_name="test-shop")
        ctx.ui_add_to_cart.append({
            "product_id": "gid://shopify/Product/123",
            "selected_variant_id": None,
            "quantity": 2,
        })
        # Frontend receives reply_lang=None when LLM decides language
        assert ctx.reply_lang is None

    def test_reply_lang_reflected_in_event_item(self):
        """Simulate the SSE event item construction from streaming.py."""
        ctx = AgentContext(reply_lang="en", shop_name="test-shop")
        intent = {
            "product_id": "gid://shopify/Product/789",
            "selected_variant_id": None,
            "quantity": 3,
        }
        # This mirrors the item construction in streaming.py
        item = {
            "product_id": intent.get("product_id"),
            "selected_variant_id": intent.get("selected_variant_id"),
            "quantity": intent.get("quantity", 1),
            "product_card": None,
            "reply_lang": getattr(ctx, "reply_lang", None),
        }
        assert item["reply_lang"] == "en"
        assert item["quantity"] == 3
