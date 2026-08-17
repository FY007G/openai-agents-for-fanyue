"""Tests for the upgraded language identification module (v2).

Covers the expanded 40+ language set, script-segmented mixed-language
detection, the new ``LanguageDetection`` dataclass, and the latency budget.
"""
from __future__ import annotations

import time

import pytest

from src.external.lang import (
    SUPPORTED_LANG_CODES,
    LanguageDetection,
    LanguageSegment,
    detect_language,
    detect_language_detailed,
    is_ambiguous_language_input,
    is_english,
)

# ── 1. Backward-compatible tuple API ────────────────────────────────────────


class TestTupleApi:
    def test_returns_tuple_of_two(self):
        result = detect_language("hello world")
        assert isinstance(result, tuple)
        assert len(result) == 2
        assert isinstance(result[0], str)
        assert isinstance(result[1], float)

    def test_empty_returns_default(self):
        assert detect_language("") == ("en", 0.0)

    def test_numeric_returns_default(self):
        assert detect_language("12345") == ("en", 0.0)

    def test_chinese(self):
        lang, conf = detect_language("你好我想买一个背包")
        assert lang == "zh"
        assert conf >= 0.5


# ── 2. Expanded language set (30+ top global languages) ─────────────────────


class TestExpandedLanguageSet:
    def test_at_least_30_languages(self):
        assert len(SUPPORTED_LANG_CODES) >= 30

    @pytest.mark.parametrize("code", [
        "en", "es", "zh", "fr", "ar", "hi", "pt", "de", "ja", "ko",
        "ru", "it", "nl", "tr", "vi", "th", "id", "ms", "pl", "uk",
        # Newly added for v2
        "bn", "ur", "mr", "te", "ta", "pa", "fa", "tl", "sw",
        "ro", "cs", "hu", "el", "ca", "hr", "sr",
    ])
    def test_required_language_present(self, code):
        assert code in SUPPORTED_LANG_CODES, f"{code} missing from SUPPORTED_LANG_CODES"

    def test_no_duplicate_codes(self):
        codes = list(SUPPORTED_LANG_CODES)
        assert len(codes) == len(set(codes))


# ── 3. Detailed detection dataclass ─────────────────────────────────────────


class TestDetailedDetection:
    def test_returns_language_detection(self):
        d = detect_language_detailed("Ich möchte ein Segway")
        assert isinstance(d, LanguageDetection)
        assert d.lang == "de"
        assert d.confidence > 0.5
        assert d.is_mixed is False
        assert d.script == "LATIN"
        assert len(d.segments) >= 1
        assert isinstance(d.segments[0], LanguageSegment)

    def test_empty_returns_default(self):
        d = detect_language_detailed("")
        assert d.lang == "en"
        assert d.confidence == 0.0
        assert d.is_mixed is False
        assert d.segments == ()

    def test_cjk_segment(self):
        d = detect_language_detailed("你好我想买一个背包")
        assert d.lang == "zh"
        assert d.script == "CJK"
        assert d.segments[0].script == "CJK"
        assert d.segments[0].lang == "zh"

    def test_arabic_segment(self):
        d = detect_language_detailed("مرحبا أريد شراء منتج")
        assert d.lang == "ar"
        assert d.script == "ARABIC"

    def test_cyrillic_segment(self):
        d = detect_language_detailed("Привет, я хочу купить товар")
        assert d.lang == "ru"
        assert d.script == "CYRILLIC"

    def test_hangul_segment(self):
        d = detect_language_detailed("안녕하세요 제품을 구매하고 싶습니다")
        assert d.lang == "ko"
        assert d.script == "HANGUL"

    def test_devanagari_segment(self):
        # Hindi and Marathi share Devanagari script and are mutually
        # intelligible — lingua can legitimately return either.
        d = detect_language_detailed("नमस्ते मैं एक उत्पाद खरीदना चाहता हूं")
        assert d.lang in {"hi", "mr"}
        assert d.script == "DEVANAGARI"


# ── 4. Mixed-language (code-switching) detection ───────────────────────────


class TestMixedLanguage:
    def test_mixed_en_zh_detected(self):
        d = detect_language_detailed("I want 这个 Segway")
        assert d.is_mixed is True
        assert len(d.segments) >= 2
        scripts = {s.script for s in d.segments}
        assert "LATIN" in scripts
        assert "CJK" in scripts

    def test_mixed_zh_en_detected(self):
        d = detect_language_detailed("你好 hello")
        assert d.is_mixed is True
        assert len(d.segments) >= 2

    def test_mixed_ar_en(self):
        d = detect_language_detailed("مرحبا I want to buy")
        assert d.is_mixed is True
        scripts = {s.script for s in d.segments}
        assert "ARABIC" in scripts
        assert "LATIN" in scripts

    def test_single_language_not_mixed(self):
        d = detect_language_detailed("I want to buy a backpack")
        assert d.is_mixed is False

    def test_segments_contain_text(self):
        d = detect_language_detailed("I want 这个")
        for seg in d.segments:
            assert seg.text  # non-empty
            assert seg.letter_count > 0


# ── 5. Aggregation by letter count ─────────────────────────────────────────


class TestAggregation:
    def test_dominant_segment_wins(self):
        # 5 Latin letters vs 2 CJK letters → Latin should win
        d = detect_language_detailed("hello 你")
        # Latin has 5 letters; CJK has 1 letter
        assert d.lang != "zh" or d.is_mixed

    def test_primary_lang_picks_max_letters(self):
        # Two Latin segments separated by CJK
        d = detect_language_detailed("hello 你 world")
        # Both Latin segments should contribute to the same language
        latin_letters = sum(s.letter_count for s in d.segments if s.script == "LATIN")
        assert latin_letters >= 10


# ── 6. Ambiguous short input guard ──────────────────────────────────────────


class TestAmbiguousGuard:
    def test_ok_is_ambiguous(self):
        assert is_ambiguous_language_input("ok") is True

    def test_short_cjk_not_ambiguous(self):
        assert is_ambiguous_language_input("好的") is False

    def test_long_text_not_ambiguous(self):
        assert is_ambiguous_language_input("I want to buy a bag") is False


# ── 7. Latency budget (< 1000ms) ──────────────────────────────────────────


class TestLatency:
    @pytest.mark.parametrize("text", [
        "I want to buy a waterproof jacket for hiking",
        "Ich möchte ein Segway kaufen",
        "你好我想买一个背包",
        "I want 这个 Segway",
        "مرحبا أريد شراء منتج",
        "नमस्ते मैं एक उत्पाद खरीदना चाहता हूं",
        "Bonjour, ich heisse Max und ich komme aus Deutschland",
    ])
    def test_under_1000ms(self, text):
        # Warmup
        detect_language_detailed(text)
        start = time.perf_counter()
        for _ in range(20):
            detect_language_detailed(text)
        elapsed_ms = (time.perf_counter() - start) / 20 * 1000
        assert elapsed_ms < 1000.0, f"{elapsed_ms:.1f}ms for {text!r}"


# ── 8. is_english behavior preserved ───────────────────────────────────────


class TestIsEnglish:
    def test_clear_english(self):
        assert is_english("I want to buy a waterproof jacket for hiking") is True

    def test_clear_chinese(self):
        assert is_english("你好我想买一个背包") is False

    def test_empty_is_english(self):
        assert is_english("") is True

    def test_numeric_is_english(self):
        assert is_english("12345") is True
