"""Reply language resolver — fuses router LLM and lingua detections.

Replaces the inline if/elif chain that previously lived in src/api/app.py.
The resolver treats the router LLM and lingua as two independent observations
and produces both a reply_lang and a structured source label for tracing.
"""
from __future__ import annotations

import logging
from typing import Literal

from src.external.lang import is_ambiguous_language_input

logger = logging.getLogger(__name__)

Source = Literal[
    "llm+lingua_agree",
    "llm_overrides_lingua",
    "llm_only",
    "lingua_only",
    "prev",
    "product_lang",
    "none",
]


def resolve_reply_lang(
    *,
    message: str,
    router_lang: str | None,
    router_lang_confidence: float | None,
    router_method: Literal["regex", "llm", "default"],
    lingua_lang: str,
    lingua_confidence: float,
    prev_reply_lang: str | None,
    product_lang: str,
    lang_confidence_threshold: float,
) -> tuple[str | None, Source]:
    """Decide reply_lang by fusing router LLM and lingua signals.

    Priority:
      1. LLM and lingua agree on a language               → llm+lingua_agree
      2. LLM has a language, lingua disagrees strongly    → llm_overrides_lingua (warn)
      3. LLM has a language, lingua weak/missing          → llm_only
      4. LLM missing, lingua above threshold & not ambiguous → lingua_only
      5. prev_reply_lang                                   → prev
      6. product_lang != "en"                              → product_lang
      7. else                                              → none (LLM decides)

    Short/ambiguous Latin inputs (e.g. "ja", "ok") never trigger lingua_only,
    regardless of detected language — de/nl short cognates are unreliable.
    Brand-only short inputs (e.g. "Navee N65i") are caught by the ambiguous
    guard and fall through to product_lang via the normal chain, so lingua is
    never trusted on unreliable short brand strings.
    """
    ambiguous = is_ambiguous_language_input(message)
    lingua_strong = lingua_confidence > lang_confidence_threshold and not ambiguous
    lingua_matches_router = (
        router_lang is not None
        and lingua_lang == router_lang
        and lingua_confidence > 0.0
    )

    # 1. LLM + lingua agree
    if router_lang and lingua_matches_router:
        logger.info(
            "[LangResolver] llm+lingua_agree router=%s lingua=%s conf=%.2f",
            router_lang, lingua_lang, lingua_confidence,
        )
        return router_lang, "llm+lingua_agree"

    # 2. LLM has language, lingua disagrees strongly
    if router_lang and lingua_strong and lingua_lang != router_lang:
        logger.warning(
            "[LangResolver] llm_overrides_lingua router=%s lingua=%s conf=%.2f (LLM wins)",
            router_lang, lingua_lang, lingua_confidence,
        )
        return router_lang, "llm_overrides_lingua"

    # 3. LLM has language, lingua weak or missing
    if router_lang:
        logger.info(
            "[LangResolver] llm_only router=%s lingua=%s conf=%.2f",
            router_lang, lingua_lang, lingua_confidence,
        )
        return router_lang, "llm_only"

    # 4. LLM missing, lingua strong and not ambiguous
    if lingua_strong:
        logger.info(
            "[LangResolver] lingua_only lingua=%s conf=%.2f (ambiguous=%s)",
            lingua_lang, lingua_confidence, ambiguous,
        )
        return lingua_lang, "lingua_only"

    # 5. Fall back to previous reply language
    if prev_reply_lang:
        logger.info(
            "[LangResolver] prev=%s (lingua=%s/%.2f below threshold or ambiguous)",
            prev_reply_lang, lingua_lang, lingua_confidence,
        )
        return prev_reply_lang, "prev"

    # 6. Fall back to product language
    if product_lang != "en":
        logger.info(
            "[LangResolver] product_lang=%s (lingua=%s/%.2f, no prev)",
            product_lang, lingua_lang, lingua_confidence,
        )
        return product_lang, "product_lang"

    logger.info(
        "[LangResolver] none (lingua=%s/%.2f, no prev, product_lang=en)",
        lingua_lang, lingua_confidence,
    )
    return None, "none"
