"""Intent Router — classifies user messages as shopping, service, or off_topic.

Two-stage approach:
1. Regex-only for high-precision, zero-latency matching (shopping/service)
2. LLM 3-class classifier for regex-unmatched queries (shopping/service/off_topic)

For off_topic with high confidence and no prior conversation context,
the LLM also generates a redirect response — single call, not two.
"""
import json
import logging
import re
from typing import Literal

from pydantic import BaseModel

from src.api.perf import t, mark

logger = logging.getLogger(__name__)


class RouterResult(BaseModel):
    intent: Literal["shopping", "service", "off_topic"]
    confidence: float
    off_topic_response: str | None = None
    reply_lang: str | None = None
    reply_lang_confidence: float | None = None
    method: Literal["regex", "llm", "default"] = "default"
    matched_rule_index: int | None = None
    matched_text: str | None = None


# ── Rule-based routing patterns ─────────────────────────────────────────

_ROUTE_RULES: list[tuple[re.Pattern, str]] = [
    # (compiled_pattern, intent)
    # Service intents (checked first — more specific keywords take priority)
    (re.compile(r"\b(?:where\s+is\s+my\s+order|order\s+status|track\s+(?:my\s+)?(?:order|package|shipment))\b", re.I), "service"),
    (re.compile(r"(?:return|refund|money\s*back|send\s*back|退货|退款)", re.I), "service"),
    (re.compile(r"(?:shipping\s+(?:status|tracking|info)|物流|快递|到哪了)", re.I), "service"),
    (re.compile(r"(?:return\s+policy|warranty|exchange\s+policy|退换|保修|换货)", re.I), "service"),
    (re.compile(r"\b(order\s*(?:number|no|#)?\s*[:\s]?\s*\d{3,}|#\d{3,})\b", re.I), "service"),
    (re.compile(r"\b(tracking\s*(?:number|no)?\s*[:\s]?\s*[A-Za-z]{2}\d{10,})\b", re.I), "service"),
    # Shopping intents
    (re.compile(r"\b(?:looking\s+for|search(?:ing)?\s+for|find\s+me|I\s+need\s+a|I\s+want\s+(?:to\s+buy|a)|show\s+me|I'm\s+looking\s+for)\b", re.I), "shopping"),
    (re.compile(r"(?:我想买|我要买|给我找|帮我找|有没有|想买|我要一个|想要|需要一件|我想看|想看看|想看下)", re.I), "shopping"),
    (re.compile(r"\b(?:best\s*seller|top\s*selling|most\s*popular|best\s*selling|bestsellers?|畅销|热销|爆款)\b", re.I), "shopping"),
    (re.compile(r"\b(?:add\s+(?:to\s+cart|the)|I'll\s+take|给我.*(?:那个|那件))\b", re.I), "shopping"),
    (re.compile(r"\b(?:in\s+stock|available|有货|库存|out\s+of\s+stock|缺货)\b", re.I), "shopping"),
    (re.compile(r"\b(保暖|防水|防雨|防寒|雨衣|raincoat|waterproof|warm|insulated|cold\s+weather)\b", re.I), "shopping"),
]

# ── LLM classifier prompt ───────────────────────────────────────────────

_CLASSIFIER_SYSTEM_PROMPT = """\
You are an intent classifier for a customer service chatbot. Classify the user's message into exactly one of three categories:

- shopping: The user wants to browse, search for, compare, or buy products, or is asking about product availability, pricing, or recommendations.
- service: The user has a post-purchase question about orders, shipping, returns, or store policies.
- off_topic: The user's message is completely unrelated to shopping or service (e.g., chitchat, general knowledge, weather, math, tech probing, asking about your internal implementation, creative writing requests).

IMPORTANT BIAS: When in doubt between "off_topic" and "shopping", choose "shopping". Misclassifying a shopping query as "off_topic" loses a customer. It is far worse to misroute a shopping query than to let an off-topic query reach the sales agent.

Shop persona: {shop_persona}

If the intent is "off_topic", also generate a brief, warm response (1-2 sentences, under 100 words) in the detected language (reply_lang) that:
1. Acknowledges the user's message
2. Explains you focus on shopping and service
3. Bridges to what you can help with
If reply_lang is null, write the response in {prev_reply_lang_instruction}.

For shopping or service intents, leave the response field as an empty string.

Also detect the user's language from the message itself. Focus on function words and sentence structure, and IGNORE brand names and product models — they are not language signals. Output the ISO 639-1 code in lowercase (e.g., "de", "nl", "en", "zh", "nb" for Norwegian Bokmål). Even short messages (2-3 words) are usually detectable — common words like "vil", "ha", "norsk", "ja", "nei", "hei", "danke", "merci", "gracias" are strong language signals. Only set reply_lang to null when you genuinely cannot tell the language (e.g., a single neutral syllable like "ok", "hmm", "yes", or pure numbers/punctuation). When in doubt between two related languages, pick the most likely one and lower reply_lang_confidence rather than returning null. Also output reply_lang_confidence (0.0-1.0): how confident you are in the detected language; set it to 0.0 when reply_lang is null.

Respond ONLY with valid JSON (no markdown, code fences, prose, or trailing text):
{"intent": "shopping"|"service"|"off_topic", "confidence": <0.0-1.0>, "reply_lang": "<iso 639-1 lowercase or null>", "reply_lang_confidence": <0.0-1.0>, "response": "<only for off_topic; empty for shopping/service>"}
"""


class IntentRouter:
    """Route user messages via regex (fast, zero-cost) or LLM classifier (for unmatched queries).

    Unmatched queries default to shopping (SalesAgent), which can hand off
    to ServiceAgent in subsequent turns.
    """

    def route(self, message: str) -> RouterResult:
        """Classify the user message via regex only (synchronous, zero-cost)."""
        msg_lower = message.strip().lower()
        for i, (pattern, intent) in enumerate(_ROUTE_RULES):
            match = pattern.search(msg_lower)
            if match:
                confidence = 0.95 if intent == "shopping" else 0.9
                logger.info(
                    "[Router] MATCHED rule[%d] intent=%s confidence=%.2f pattern='%s' matched_text='%s' message='%s'",
                    i, intent, confidence, pattern.pattern, match.group(), message[:80],
                )
                return RouterResult(
                    intent=intent, confidence=confidence,
                    method="regex", matched_rule_index=i, matched_text=match.group(),
                )

        logger.info(
            "[Router] NO_MATCH default=shopping confidence=0.50 message='%s'",
            message[:80],
        )
        return RouterResult(intent="shopping", confidence=0.5, method="default")

    async def route_with_llm(
        self,
        message: str,
        shop_persona: str | None = None,
        prev_reply_lang: str | None = None,
        conversation_context: dict | None = None,
    ) -> RouterResult:
        """Two-stage routing: regex first, LLM classifier for unmatched queries.

        Returns a RouterResult. If off_topic with high confidence, includes
        off_topic_response generated by the LLM (single call, not two).
        On LLM failure, falls back to the regex-only result (shopping default).

        ``conversation_context`` (optional) carries signals from the previous
        turn — last assistant message, conversation_stage, current_product_id,
        current_agent_name — so the LLM classifier can disambiguate short
        follow-ups (e.g. "查到了么？" after a discount-query offer).
        """
        _pt = t()
        # Stage 1: regex (zero-cost, synchronous)
        regex_result = self.route(message)
        _pt = mark("router.regex", _pt, intent=regex_result.intent, method=regex_result.method)
        if regex_result.confidence >= 0.9:
            logger.info("[Router] Regex matched (conf=%.2f), skipping LLM classifier", regex_result.confidence)
            return regex_result

        # Stage 2: LLM classifier for unmatched/low-confidence queries
        logger.info("[Router] Regex no match (conf=%.2f), calling LLM classifier", regex_result.confidence)
        llm_result = await _classify_with_llm(message, shop_persona, prev_reply_lang, conversation_context)
        _pt = mark("router.llm", _pt, hit=llm_result is not None)
        if llm_result is not None:
            return llm_result

        # Fallback: regex-only result (shopping default)
        logger.warning("[Router] LLM classifier failed, falling back to regex result")
        regex_result.method = "default"
        return regex_result


def _build_conversation_context_block(conversation_context: dict | None) -> str:
    """Render a conversation-context hint block for the LLM classifier prompt.

    Returns an empty string when no useful context is available, so the
    prompt stays compact for first-turn / context-less calls.
    """
    if not conversation_context:
        return ""

    parts: list[str] = []
    agent_name = conversation_context.get("current_agent_name")
    stage = conversation_context.get("conversation_stage")
    last_msg = conversation_context.get("last_assistant_message")
    product_id = conversation_context.get("current_product_id")

    if agent_name:
        parts.append(f"current_agent={agent_name}")
    if stage and stage != "greeting":
        parts.append(f"conversation_stage={stage}")
    if product_id:
        parts.append(f"current_product_id={product_id}")
    if last_msg:
        # Truncate to keep the prompt compact; the LLM only needs the gist.
        snippet = last_msg[:200].replace("\n", " ").strip()
        if snippet:
            parts.append(f"last_assistant_message=\"{snippet}\"")

    if not parts:
        return ""

    return (
        "\n\nConversation context (from the previous turn — use to disambiguate "
        "short follow-ups like \"查到了么？\", \"yes\", \"the first one\"). When the "
        "user's message is a short follow-up that clearly continues the prior "
        "turn's flow, keep the same intent as the current_agent. Only switch to "
        "service when the user explicitly raises a post-purchase topic (orders, "
        "shipping, returns, policies).\n"
        + "\n".join(parts)
    )


async def _classify_with_llm(
    message: str,
    shop_persona: str | None,
    prev_reply_lang: str | None,
    conversation_context: dict | None = None,
) -> RouterResult | None:
    """Call LLM for 3-class intent classification + off_topic response generation.

    Also asks the LLM to detect the user's language (reply_lang) from the message.
    prev_reply_lang is used as the off_topic response language fallback when the
    LLM cannot detect a language (reply_lang is null).
    Returns None on failure (caller should fall back to regex result).
    """
    from src import config

    try:
        import litellm
    except ImportError:
        logger.error("[Router] litellm not installed, cannot run LLM classifier")
        return None

    # Build the off_topic response language fallback instruction.
    if prev_reply_lang:
        prev_reply_lang_instruction = f"the previous conversation language ({prev_reply_lang})"
    else:
        prev_reply_lang_instruction = (
            "the most appropriate language based on the user's message and shop persona"
        )

    # Build system prompt (every shop has a persona; fall back to a generic one if absent).
    # Use replace() instead of .format() so the JSON schema's literal braces stay intact.
    context_block = _build_conversation_context_block(conversation_context)
    system_prompt = (
        _CLASSIFIER_SYSTEM_PROMPT
        .replace("{shop_persona}", shop_persona or "a customer service chatbot")
        .replace("{prev_reply_lang_instruction}", prev_reply_lang_instruction)
    )
    if context_block:
        # Insert the context block right before the JSON schema line so it
        # reads as additional guidance, not a structural change.
        system_prompt = system_prompt + context_block

    # Intent 分类是轻量任务，优先用便宜的 router 专用模型（如 DeepSeek），
    # 未配置则退回主模型。通过 router_thinking_extra_body() 关闭思考以省 token。
    router_model = config.LLM_ROUTER_MODEL or config.LLM_PRIMARY_MODEL
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": message},
    ]

    # 两次尝试：router 专用模型失败 → 主模型兜底。每个模型用各自兼容的 extra_body
    # （litellm Router 的 fallback 不会按 provider 重算 extra_body，所以手动切）。
    attempts = [(router_model, config.router_thinking_extra_body())]
    if router_model != config.LLM_PRIMARY_MODEL:
        attempts.append((config.LLM_PRIMARY_MODEL, config.gemini_thinking_extra_body()))

    text = ""
    last_error: Exception | None = None
    for model, extra_body in attempts:
        try:
            response = await litellm.acompletion(
                model=model,
                messages=messages,
                max_tokens=256,
                extra_body=extra_body,
            )
            text = response.choices[0].message.content or ""
            if len(attempts) > 1 and model != router_model:
                logger.warning("[Router] %s failed, succeeded via fallback model=%s", router_model, model)
            break
        except Exception as e:
            last_error = e
            logger.warning("[Router] classifier model=%s failed: %s", model, e)

    if not text and last_error is not None:
        logger.error("[Router] LLM classifier call failed (all attempts): %s", last_error)
        return None

    # Parse JSON response
    try:
        # Strip markdown code fences if present
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned.rsplit("```", 1)[0]
        cleaned = cleaned.strip()

        data = json.loads(cleaned)
    except (json.JSONDecodeError, ValueError) as e:
        logger.warning("[Router] LLM classifier returned invalid JSON: %s | raw: %s", e, text[:200])
        return None

    intent = data.get("intent", "shopping")
    confidence = float(data.get("confidence", 0.5))
    response_text = data.get("response", "")

    # Validate intent value
    if intent not in ("shopping", "service", "off_topic"):
        logger.warning("[Router] LLM returned invalid intent '%s', defaulting to shopping", intent)
        intent = "shopping"

    # Clamp confidence
    confidence = max(0.0, min(1.0, confidence))

    # Off-topic confidence gate: low confidence → safe default (shopping)
    if intent == "off_topic" and confidence < config.ROUTER_LLM_OFF_TOPIC_CONFIDENCE:
        logger.info(
            "[Router] LLM off_topic confidence %.2f < threshold %.2f, falling back to shopping",
            confidence, config.ROUTER_LLM_OFF_TOPIC_CONFIDENCE,
        )
        return RouterResult(intent="shopping", confidence=0.5, method="default")

    # Parse and validate reply_lang against the supported-language whitelist.
    # LLM may return null, missing, or an out-of-whitelist code — all collapse to None.
    from src.external.lang import SUPPORTED_LANG_CODES
    raw_reply_lang = data.get("reply_lang")
    reply_lang: str | None = None
    if isinstance(raw_reply_lang, str):
        normalized = raw_reply_lang.strip().lower()
        # Normalize Norwegian macrolanguage code "no" to Bokmål "nb".
        # lingua only emits nb/nn, so mapping no→nb keeps LLM and lingua
        # detections aligned in lang_resolver and avoids false mismatch warnings.
        if normalized == "no":
            normalized = "nb"
        if normalized in SUPPORTED_LANG_CODES:
            reply_lang = normalized
        else:
            logger.warning("[Router] LLM returned unsupported reply_lang '%s', ignoring", raw_reply_lang)

    # Parse reply_lang_confidence (clamped to [0,1]); None when absent or invalid.
    raw_reply_lang_conf = data.get("reply_lang_confidence")
    reply_lang_confidence: float | None = None
    if raw_reply_lang_conf is not None:
        try:
            reply_lang_confidence = max(0.0, min(1.0, float(raw_reply_lang_conf)))
        except (TypeError, ValueError):
            logger.warning("[Router] LLM returned invalid reply_lang_confidence '%s', ignoring", raw_reply_lang_conf)

    logger.info(
        "[Router] LLM result: intent=%s confidence=%.2f reply_lang=%s reply_lang_conf=%s "
        "has_response=%s message='%s'",
        intent, confidence, reply_lang, reply_lang_confidence, bool(response_text), message[:80],
    )

    return RouterResult(
        intent=intent,
        confidence=confidence,
        off_topic_response=response_text if intent == "off_topic" else None,
        reply_lang=reply_lang,
        reply_lang_confidence=reply_lang_confidence,
        method="llm",
    )
