"""Tests for src.agent_core.lang_resolver.resolve_reply_lang — fuses router LLM
and lingua detections into a single reply_lang + source label."""
from src.agent_core.lang_resolver import resolve_reply_lang

THRESHOLD = 0.5


class TestLLMAndLinguaAgreement:
    def test_agree_on_de(self):
        lang, source = resolve_reply_lang(
            message="Ich möchte ein Segway kaufen",
            router_lang="de", router_lang_confidence=0.9, router_method="llm",
            lingua_lang="de", lingua_confidence=0.9,
            prev_reply_lang=None, product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "llm+lingua_agree"

    def test_agree_with_zero_lingua_conf_falls_to_llm_only(self):
        # lingua_confidence=0 means lingua didn't really agree (no signal)
        lang, source = resolve_reply_lang(
            message="Ich möchte ein Segway",
            router_lang="de", router_lang_confidence=0.9, router_method="llm",
            lingua_lang="de", lingua_confidence=0.0,
            prev_reply_lang=None, product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "llm_only"


class TestLLMOverridesLingua:
    def test_llm_de_overrides_lingua_nl_strong(self):
        lang, source = resolve_reply_lang(
            message="Wie ist der navee",
            router_lang="de", router_lang_confidence=0.9, router_method="llm",
            lingua_lang="nl", lingua_confidence=0.9,
            prev_reply_lang=None, product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "llm_overrides_lingua"

    def test_llm_de_with_weak_lingua_nl_is_llm_only(self):
        lang, source = resolve_reply_lang(
            message="Wie ist der navee",
            router_lang="de", router_lang_confidence=0.9, router_method="llm",
            lingua_lang="nl", lingua_confidence=0.2,
            prev_reply_lang=None, product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "llm_only"


class TestLinguaOnly:
    def test_lingua_strong_when_llm_none(self):
        lang, source = resolve_reply_lang(
            message="Ich möchte ein Segway kaufen",
            router_lang=None, router_lang_confidence=None, router_method="default",
            lingua_lang="de", lingua_confidence=0.9,
            prev_reply_lang=None, product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "lingua_only"

    def test_lingua_below_threshold_falls_to_prev(self):
        lang, source = resolve_reply_lang(
            message="Ich möchte",
            router_lang=None, router_lang_confidence=None, router_method="default",
            lingua_lang="de", lingua_confidence=0.3,
            prev_reply_lang="de", product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "prev"


class TestAmbiguousGuard:
    def test_short_ambiguous_lingua_en_keeps_prev(self):
        # 'ok' detected as en high-confidence, ambiguous → prev wins
        lang, source = resolve_reply_lang(
            message="ok",
            router_lang=None, router_lang_confidence=None, router_method="default",
            lingua_lang="en", lingua_confidence=0.9,
            prev_reply_lang="de", product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "prev"

    def test_short_cognate_ja_keeps_prev_nl(self):
        # 'ja' (yes in de/nl) detected as de high-confidence, but ambiguous
        # (≤4 chars, Latin only) → must not switch language, prev wins
        lang, source = resolve_reply_lang(
            message="ja",
            router_lang=None, router_lang_confidence=None, router_method="default",
            lingua_lang="de", lingua_confidence=0.9,
            prev_reply_lang="nl", product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "nl"
        assert source == "prev"

    def test_long_german_not_ambiguous_uses_lingua(self):
        lang, source = resolve_reply_lang(
            message="Ich möchte ein Segway kaufen",
            router_lang=None, router_lang_confidence=None, router_method="default",
            lingua_lang="de", lingua_confidence=0.9,
            prev_reply_lang="nl", product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "lingua_only"


class TestRegexShortcut:
    def test_regex_no_prev_lingua_strong_uses_lingua(self):
        # regex hit, no LLM lang, no prev, lingua strong & unambiguous
        # → lingua wins (fixes: a clear English message to a German store now
        # replies in English instead of being forced to product_lang)
        lang, source = resolve_reply_lang(
            message="I want to return my order",
            router_lang=None, router_lang_confidence=None, router_method="regex",
            lingua_lang="en", lingua_confidence=0.95,
            prev_reply_lang=None, product_lang="de",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "en"
        assert source == "lingua_only"

    def test_regex_no_prev_weak_lingua_uses_product_lang(self):
        # regex hit, no prev, lingua below threshold → product_lang wins
        lang, source = resolve_reply_lang(
            message="best seller für Segway",
            router_lang=None, router_lang_confidence=None, router_method="regex",
            lingua_lang="en", lingua_confidence=0.2,
            prev_reply_lang=None, product_lang="de",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "product_lang"

    def test_regex_no_prev_ambiguous_uses_product_lang(self):
        # regex hit, no prev, short ambiguous input (lingua unreliable) →
        # product_lang wins via the normal fallback chain
        lang, source = resolve_reply_lang(
            message="ok",
            router_lang=None, router_lang_confidence=None, router_method="regex",
            lingua_lang="en", lingua_confidence=0.9,
            prev_reply_lang=None, product_lang="de",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "product_lang"

    def test_regex_no_prev_product_lang_en_returns_none(self):
        lang, source = resolve_reply_lang(
            message="best seller für Segway",
            router_lang=None, router_lang_confidence=None, router_method="regex",
            lingua_lang="en", lingua_confidence=0.2,
            prev_reply_lang=None, product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang is None
        assert source == "none"

    def test_regex_with_prev_uses_prev(self):
        # regex hit but we have prev → normal fallback chain; with an ambiguous
        # short input lingua_only is skipped and prev wins
        lang, source = resolve_reply_lang(
            message="ok",
            router_lang=None, router_lang_confidence=None, router_method="regex",
            lingua_lang="en", lingua_confidence=0.9,
            prev_reply_lang="de", product_lang="de",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "prev"


class TestFallbackChain:
    def test_all_none_product_lang_en_returns_none(self):
        lang, source = resolve_reply_lang(
            message="x",
            router_lang=None, router_lang_confidence=None, router_method="default",
            lingua_lang="en", lingua_confidence=0.3,
            prev_reply_lang=None, product_lang="en",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang is None
        assert source == "none"

    def test_no_prev_uses_product_lang_when_not_en(self):
        lang, source = resolve_reply_lang(
            message="x",
            router_lang=None, router_lang_confidence=None, router_method="default",
            lingua_lang="fr", lingua_confidence=0.3,
            prev_reply_lang=None, product_lang="de",
            lang_confidence_threshold=THRESHOLD,
        )
        assert lang == "de"
        assert source == "product_lang"
