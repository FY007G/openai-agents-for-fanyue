"""SSE streaming helpers — convert SDK stream events to SSE format.

When SalesAgent completes a text message, extracts any product IDs mentioned
in the text and emits a `product_cards` event with structured ProductCard data
for the frontend to render. Product card data is read from SDK session history
(function_call_output items from product_search/best_seller tools).
"""
import asyncio
import json
import logging
import re
from typing import AsyncGenerator, Callable

from agents.memory import Session

from litellm.exceptions import MidStreamFallbackError, ServiceUnavailableError

from agents import (
    HandoffOutputItem,
    ItemHelpers,
    MessageOutputItem,
    RawResponsesStreamEvent,
    RunItemStreamEvent,
    ToolCallItem,
    ToolCallOutputItem,
)

logger = logging.getLogger(__name__)
_trace_detail = logging.getLogger("agents.trace_detail")
sse_out_logger = logging.getLogger("agents.sse_out")

# Matches Shopify GID like gid://shopify/Product/7894798729285
_PRODUCT_ID_PATTERN = re.compile(r"gid://shopify/Product/\d+")

# Tool names that return product data in structured JSON
_PRODUCT_TOOL_NAMES = {"product_search", "best_seller"}


class _ProductIDFilter:
    """Streaming state machine that suppresses product ID patterns from text deltas.

    Detects patterns like "(ID: gid://shopify/Product/12345)" and omits them,
    while passing through all other text immediately. This allows true
    token-by-token streaming without exposing raw product IDs to the frontend.
    Also handles backtick-wrapped variants: (ID: `gid://shopify/Product/12345`)
    """

    _ID_PREFIX = "(ID: gid://shopify/Product/"
    _OPEN_PARENS = ("(", "（")
    _CLOSE_PARENS = (")", "）")

    def __init__(self):
        self._buffer = ""
        self._buffering = False

    def feed(self, delta: str) -> str:
        """Process an incoming text delta and return display-safe text."""
        output = []
        for ch in delta:
            if not self._buffering:
                if ch in self._OPEN_PARENS:
                    self._buffering = True
                    self._buffer = ch
                else:
                    output.append(ch)
            else:
                self._buffer += ch
                if ch in self._CLOSE_PARENS and self._is_complete_id():
                    self._buffer = ""
                    self._buffering = False
                elif not self._is_valid_prefix():
                    output.append(self._buffer)
                    self._buffer = ""
                    self._buffering = False
        return "".join(output)

    def flush(self) -> str:
        """Emit any remaining buffered text. Call at end of message or stream."""
        if self._buffer:
            text = self._buffer
            self._buffer = ""
            self._buffering = False
            return text
        return ""

    @staticmethod
    def _normalize_parens(buf: str) -> str:
        """Normalize full-width and backtick variants before prefix/completeness checks.

        LLMs may output:
        - Full-width parentheses: （ID: gid://.../123）
        - Backtick-wrapped GIDs: (ID: `gid://.../123`)
        Normalizing to ASCII parens and stripping backticks lets existing checks work.
        """
        buf = buf.replace("`", "")
        buf = buf.replace("（", "(").replace("）", ")")
        return buf

    def _is_complete_id(self) -> bool:
        buf = self._normalize_parens(self._buffer)
        if not buf.startswith(self._ID_PREFIX) or not buf.endswith(")"):
            return False
        middle = buf[len(self._ID_PREFIX) : -1]
        return len(middle) > 0 and middle.isdigit()

    def _is_valid_prefix(self) -> bool:
        buf = self._normalize_parens(self._buffer)
        prefix = self._ID_PREFIX
        if len(buf) <= len(prefix):
            return buf == prefix[: len(buf)]
        if buf[: len(prefix)] != prefix:
            return False
        tail = buf[len(prefix) :]
        for i, ch in enumerate(tail):
            if ch == ")" and i == len(tail) - 1:
                return True
            if not ch.isdigit():
                return False
        return True


# All internal tool names that must never appear in customer-facing text
INTERNAL_TOOL_NAMES = [
    "product_search", "best_seller", "add_to_cart", "discount_query",
    "update_user_profile", "checkout", "bundle_query",
    "transfer_to_human", "get_customer_outreach_history",
    "query_service_info", "query_shopping_options",
    "order_lookup", "order_query", "return_query", "shipping_query",
    "policy_query", "knowledge_search", "list_knowledge_files",
    "read_knowledge_document", "return_tool", "review_query",
    "transfer_to_service_agent", "transfer_to_sales_agent",
]


class _ToolNameFilter:
    """Streaming state machine that suppresses internal tool names from text deltas.

    Uses a Trie (prefix tree) of tool names for character-by-character matching.
    When a potential tool name prefix is detected, buffers incoming characters.
    If the buffer completes a known tool name → suppress it.
    If the buffer diverges from all known prefixes → flush buffered chars.

    Handles backtick-wrapped names (e.g. `product_search`) by stripping
    backticks before Trie lookup, similar to _ProductIDFilter.
    """

    _BACKTICK = "`"

    def __init__(self, tool_names: list[str]):
        self._trie: dict = {}
        for name in tool_names:
            node = self._trie
            for ch in name:
                key = ch.lower()
                if key not in node:
                    node[key] = {}
                node = node[key]
            node["__end__"] = True
        self._buffer = ""
        self._node: dict | None = None
        self._suppress_matched = False

    def feed(self, delta: str) -> str:
        """Process incoming text delta and return display-safe text."""
        output = []
        for ch in delta:
            if self._buffering:
                self._buffer += ch
                # Backtick is transparent to the Trie — just buffer it
                if ch == self._BACKTICK:
                    continue
                key = ch.lower()
                if self._node is not None and key in self._node:
                    self._node = self._node[key]
                    if self._node.get("__end__"):
                        # Potential complete match — wait for next char to
                        # confirm word boundary (suppress) or continuation
                        # (flush). Mark as suppressed pending boundary check.
                        self._suppress_matched = True
                else:
                    if self._suppress_matched:
                        # Previous char completed a tool name; this char is
                        # the boundary. Suppress the name, keep boundary char.
                        self._reset()
                        output.append(ch)
                    else:
                        # Diverged from all tool names → flush buffer
                        output.append(self._buffer)
                        self._reset()
            else:
                if ch == self._BACKTICK:
                    # Start buffering — backtick often wraps tool names
                    self._buffer = ch
                    self._node = self._trie
                else:
                    key = ch.lower()
                    if key in self._trie:
                        self._buffer = ch
                        self._node = self._trie[key]
                        if self._node.get("__end__"):
                            # Single-char tool name (unlikely but safe)
                            self._reset()
                    else:
                        output.append(ch)
        return "".join(output)

    def flush(self) -> str:
        """Emit any remaining buffered text. Call at end of message or stream.

        If a tool name was matched but no boundary char followed (stream ended),
        suppress the matched name. Otherwise, flush buffered text as-is.
        """
        if self._buffer:
            if self._suppress_matched:
                # Complete tool name at end of stream — suppress it
                self._reset()
                return ""
            text = self._buffer
            self._reset()
            return text
        return ""

    def _reset(self):
        self._buffer = ""
        self._node = None
        self._suppress_matched = False

    @property
    def _buffering(self) -> bool:
        return bool(self._buffer)


# Brief transitional phrase emitted as first_token when SalesAgent calls a tool
# without preceding text. Keeps TTFT bounded to (router + 1st LLM) instead of
# waiting for the post-tool 2nd LLM call. Reply-language aware.
_TRANSITIONAL_PHRASES: dict[str, str] = {
    "zh": "正在为您查询……",
    "en": "Let me look that up for you…",
    "de": "Einen Moment, ich suche das für Sie…",
    "fr": "Un instant, je cherche cela pour vous…",
    "es": "Un momento, lo busco para usted…",
    "it": "Un momento, lo cerco per lei…",
    "pt": "Um momento, deixo-me procurar isso…",
    "nl": "Een moment, ik zoek dat even voor u…",
    "ja": "少々お待ちください、お調べします……",
    "ko": "잠시만요, 확인해 드릴게요…",
    "nb": "Et øyeblikk, jeg skal se etter det…",
    "sv": "Ett ögonblick, jag letar efter det…",
    "da": "Et øjeblik, jeg søger det lige…",
    "ru": "Минуточку, я посмотрю…",
}


def _transitional_phrase(reply_lang: str | None) -> str:
    if reply_lang and reply_lang in _TRANSITIONAL_PHRASES:
        return _TRANSITIONAL_PHRASES[reply_lang]
    return _TRANSITIONAL_PHRASES["en"]


async def stream_to_sse(
    stream_events: AsyncGenerator,
    context=None,
    session: Session | None = None,
    session_id: str | None = None,
    on_run_item: Callable[[], None] | None = None,
    is_retry: bool = False,
    on_message: Callable[[str], None] | None = None,
) -> AsyncGenerator[str, None]:
    """Convert SDK stream events to SSE-formatted strings.

    Yields SSE lines:
        event: text          data: {"token": "Hello"}
        event: tool_call     data: {"tool": "product_search", "status": "calling"}
        event: tool_result   data: {"tool": "product_search", "output": "..."}
        event: message       data: {"agent": "SalesAgent", "text": "..."}
        event: product_cards data: {"cards": [{...}, ...]}
        event: handoff       data: {"from": ..., "to": ...}
        event: done          data: {}

    Empty-response detection: when ``on_run_item`` is provided, it is invoked
    once on the first ``RunItemStreamEvent``. Callers can use this to detect
    whether the LLM produced any output (text or tool call). If the stream
    ends without ``on_run_item`` firing, the LLM returned an empty response.

    Retry handling: when ``is_retry=True``, the transitional-phrase injection
    is skipped (the first attempt already emitted it; re-emitting would
    duplicate the placeholder).

    Last-message capture: when ``on_message`` is provided, it is invoked with
    the cleaned assistant text on every MessageOutputItem. Callers can use
    this to persist the last assistant message for the next turn's router
    context.
    """
    _id_filter = _ProductIDFilter()
    _tool_filter = _ToolNameFilter(INTERNAL_TOOL_NAMES)
    _first_token_t = None
    from src.api.perf import t as _perf_t, mark as _perf_mark
    _INJECTION_TIMEOUT = 4.0  # seconds to wait for first LLM token before injecting a transitional phrase
    try:
        _aiter = stream_events.__aiter__()
        # Track the pending __anext__() as a Task so we can race it against a
        # timeout WITHOUT cancelling it (cancelling __anext__ closes the async
        # generator and truncates the rest of the stream).
        _pending_next = asyncio.ensure_future(_aiter.__anext__())
        while True:
            if _first_token_t is None and not is_retry:
                # Race the next event against the injection timeout. If the
                # timeout wins, emit a transitional phrase but leave the
                # pending __anext__() running so subsequent events still arrive.
                _timeout_task = asyncio.ensure_future(asyncio.sleep(_INJECTION_TIMEOUT))
                _done, _pending = await asyncio.wait(
                    {_pending_next, _timeout_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if _timeout_task in _done and _pending_next not in _done:
                    phrase = _transitional_phrase(getattr(context, "reply_lang", None) if context else None)
                    _first_token_t = _perf_t()
                    _perf_mark("stream.first_token", _first_token_t)
                    _trace_detail.info("[TransitionalInject] timeout phrase=%s", phrase)
                    yield sse_event("text", {"token": phrase}, session_id=session_id)
                    # _pending_next is still running — loop and re-await it.
                    continue
                # Event arrived before timeout — cancel the sleep and fall through.
                _timeout_task.cancel()
                try:
                    event = _pending_next.result()
                except StopAsyncIteration:
                    break
            else:
                # First token already emitted (or retry: skip placeholder injection)
                # — no injection needed, just await.
                try:
                    event = await _pending_next
                except StopAsyncIteration:
                    break

            # Advance to the next event before processing the current one.
            # Without this, the loop would re-await the same completed future
            # and re-process the same event indefinitely.
            _pending_next = asyncio.ensure_future(_aiter.__anext__())

            if isinstance(event, RawResponsesStreamEvent):
                try:
                    if (
                        hasattr(event.data, "type")
                        and event.data.type == "response.output_text.delta"
                        and hasattr(event.data, "delta")
                        and event.data.delta
                    ):
                        if _first_token_t is None:
                            _first_token_t = _perf_t()
                            _perf_mark("stream.first_token", _first_token_t)
                        # Chain: tool name filter first, then product ID filter
                        step1 = _tool_filter.feed(event.data.delta)
                        if step1:
                            filtered = _id_filter.feed(step1)
                            if filtered:
                                yield sse_event("text", {"token": filtered}, session_id=session_id)
                except Exception:
                    pass

            elif isinstance(event, RunItemStreamEvent):
                if on_run_item is not None:
                    try:
                        on_run_item()
                    except Exception:
                        logger.debug("[stream_to_sse] on_run_item callback raised", exc_info=True)
                if isinstance(event.item, MessageOutputItem):
                    # Flush any remaining buffered text from both filters
                    tool_flush = _tool_filter.flush()
                    if tool_flush:
                        id_flush = _id_filter.feed(tool_flush)
                        if id_flush:
                            yield sse_event("text", {"token": id_flush}, session_id=session_id)
                    remaining = _id_filter.flush()
                    if remaining:
                        yield sse_event("text", {"token": remaining}, session_id=session_id)

                    text = ItemHelpers.text_message_output(event.item)
                    if text:
                        agent_name = event.item.agent.name if hasattr(event.item, "agent") else "Unknown"

                        # Strip product ID patterns from displayed text
                        clean_text = _strip_product_ids(text)

                        _trace_detail.info("[Agent] %s replied: %s", agent_name, _truncate(clean_text, 300))

                        # 1. Always emit message first
                        yield sse_event("message", {
                            "agent": agent_name,
                            "text": clean_text,
                        }, session_id=session_id)

                        # Capture last assistant message for next turn's router context
                        if on_message is not None:
                            try:
                                on_message(clean_text)
                            except Exception:
                                logger.debug("[stream_to_sse] on_message callback raised", exc_info=True)

                        # 2. If add_to_cart intent exists, emit add_to_cart (skip product_cards)
                        if context and hasattr(context, "ui_add_to_cart") and context.ui_add_to_cart:
                            items = []
                            for intent in context.ui_add_to_cart:
                                pid = intent.get("product_id", "")
                                card = await extract_product_card_by_id(pid, session) if session and pid else None
                                if not card:
                                    logger.warning("[UI] No product card found for add_to_cart product_id=%s", pid)
                                items.append({
                                    "product_id": pid,
                                    "selected_variant_id": intent.get("selected_variant_id"),
                                    "quantity": intent.get("quantity", 1),
                                    "product_card": card,
                                    "reply_lang": getattr(context, "reply_lang", None),
                                })
                            logger.info("[UI] Emitting add_to_cart: %d items", len(items))
                            yield sse_event("add_to_cart", items, session_id=session_id)
                            context.ui_add_to_cart = []
                        # 3. If checkout intent exists, emit checkout
                        elif context and hasattr(context, "ui_checkout") and context.ui_checkout:
                            logger.info("[UI] Emitting checkout: discount_code=%s", context.ui_checkout.get("discount_code"))
                            yield sse_event("checkout", context.ui_checkout, session_id=session_id)
                            context.ui_checkout = None
                        else:
                            # 4. No add_to_cart or checkout intent — emit product_cards as usual,
                            #    UNLESS the user already added via the frontend Add-to-Cart button
                            #    (past-tense message). The agent's ack text still contains the
                            #    product GID (required by SalesAgent prompt for normal turns),
                            #    which would be re-extracted into a redundant product card.
                            #
                            # The flag is turn-scoped: the chat endpoint sets it at turn start
                            # and resets it next turn, so we do NOT consume it here — every
                            # MessageOutputItem in this turn (LLM may emit several) must skip
                            # product_cards extraction.
                            if getattr(context, "skip_product_cards", False):
                                logger.info("[UI] Skipping product_cards SSE (past-tense add-to-cart)")
                            else:
                                cards = await _extract_product_cards(text, context, session)
                                if cards:
                                    yield sse_event("product_cards", {"cards": cards, "reply_lang": getattr(context, "reply_lang", None)}, session_id=session_id)

                    # human_handoff is emitted after the stream loop completes,
                    # so it always comes after the final AI text regardless of
                    # how many MessageOutputItems the agent produces this turn.

                elif isinstance(event.item, ToolCallItem):
                    tool_name = getattr(event.item, "raw_item", None)
                    name = ""
                    args_str = ""
                    if tool_name and hasattr(tool_name, "function"):
                        name = tool_name.function.name
                        args_str = tool_name.function.arguments or ""
                    elif tool_name and hasattr(tool_name, "name"):
                        name = tool_name.name
                        args_str = getattr(tool_name, "arguments", "") or ""

                    # Parse and pretty-print tool arguments
                    try:
                        args_obj = json.loads(args_str) if args_str else {}
                        _trace_detail.info("[ToolCall] %s | args: %s", name, json.dumps(args_obj, ensure_ascii=False))
                    except (json.JSONDecodeError, TypeError):
                        _trace_detail.info("[ToolCall] %s | raw_args: %s", name, _truncate(args_str, 500))

                    # Safety-net transitional phrase: if the agent called a tool
                    # without streaming any text first, emit a brief canned
                    # phrase in reply_lang so the user sees immediate feedback
                    # (TTFT bounded to router + 1st LLM, not the 2nd LLM).
                    # Skip on retry: first attempt already emitted a placeholder.
                    if _first_token_t is None and not is_retry:
                        phrase = _transitional_phrase(getattr(context, "reply_lang", None) if context else None)
                        _first_token_t = _perf_t()
                        _perf_mark("stream.first_token", _first_token_t)
                        _trace_detail.info("[TransitionalInject] tool=%s phrase=%s", name, phrase)
                        yield sse_event("text", {"token": phrase}, session_id=session_id)

                    yield sse_event("tool_call", {"tool": name, "status": "calling"}, session_id=session_id)

                elif isinstance(event.item, ToolCallOutputItem):
                    output_str = str(event.item.output)
                    _trace_detail.info("[ToolResult] output: %s", _truncate(output_str, 1000))
                    yield sse_event("tool_result", {"output": output_str[:500]}, session_id=session_id)

                    # ── UI payload emission: tool just executed, context data is ready ──

                    # ui_discounts
                    if context and hasattr(context, "ui_discounts") and context.ui_discounts:
                        logger.info("[UI] Emitting discount_card: %d items", len(context.ui_discounts))
                        yield sse_event("discount_card", {"discounts": context.ui_discounts}, session_id=session_id)
                        context.ui_discounts = []

                    # ui_reviews
                    if context and hasattr(context, "ui_reviews") and context.ui_reviews:
                        logger.info("[UI] Emitting review_card: %d items", len(context.ui_reviews))
                        yield sse_event("review_card", {"reviews": context.ui_reviews}, session_id=session_id)
                        context.ui_reviews = []

                    # ui_bundles
                    if context and hasattr(context, "ui_bundles") and context.ui_bundles:
                        logger.info("[UI] Emitting bundle_card: %d items", len(context.ui_bundles))
                        yield sse_event("bundle_card", {"bundles": context.ui_bundles}, session_id=session_id)
                        context.ui_bundles = []

                    # ui_human_handoff: deferred to MessageOutputItem (after LLM reply)

                    # ui_add_to_cart: deferred to MessageOutputItem (after LLM reply)

                    # ui_checkout: deferred to MessageOutputItem (after LLM reply)

                elif isinstance(event.item, HandoffOutputItem):
                    _trace_detail.info(
                        "[Handoff] %s → %s",
                        event.item.source_agent.name,
                        event.item.target_agent.name,
                    )
                    yield sse_event("handoff", {
                        "from": event.item.source_agent.name,
                        "to": event.item.target_agent.name,
                    }, session_id=session_id)
    except MidStreamFallbackError as e:
        # Router 已耗尽 primary + fallback，向用户输出友好文案而非 503 透传
        logger.error("[Stream] MidStreamFallbackError (router exhausted): %s", e)
        yield sse_event("error", {
            "message": "I'm having trouble connecting to the model right now. Please try again in a moment."
        }, session_id=session_id)
    except ServiceUnavailableError as e:
        logger.error("[Stream] ServiceUnavailableError: %s", e)
        yield sse_event("error", {
            "message": "The AI service is temporarily unavailable. Please retry shortly."
        }, session_id=session_id)
    except Exception as e:
        logger.error("Stream error: %s", e)
        yield sse_event("error", {"message": str(e)[:200]}, session_id=session_id)

    # Emit human_handoff LAST, after all AI text for the turn. Only on clean
    # exit — on error the field is cleared by the per-turn reset in app.py
    # so it won't leak to the next turn.
    if context and hasattr(context, "ui_human_handoff") and context.ui_human_handoff:
        logger.info("[UI] Emitting human_handoff (post-stream): %s",
                    str(context.ui_human_handoff.get("summary", ""))[:100])
        yield sse_event("human_handoff", context.ui_human_handoff, session_id=session_id)
        context.ui_human_handoff = None
    # Note: "done" event is emitted by app.py after stream completes,
    # not here, to avoid duplicate done events.


async def _extract_product_cards(text: str, context, session: Session | None) -> list[dict]:
    """From SalesAgent's text, find mentioned products and return
    matching ProductCard structs from SDK session tool_results.

    Strategy:
    1. ID-based: regex-find product GIDs in text, match against session history
    2. Title-based fallback: when no IDs found, match product titles from
       session history against the text (most recent tool results first)
    """
    # Find all product IDs in the order they appear in the text
    mentioned_ids = _PRODUCT_ID_PATTERN.findall(text)

    if mentioned_ids:
        # Deduplicate while preserving first-mention order
        seen = set()
        ordered_ids = []
        for pid in mentioned_ids:
            if pid not in seen:
                seen.add(pid)
                ordered_ids.append(pid)

        product_map = await _build_product_map(session)
        if product_map is None:
            return []

        # Return cards for mentioned IDs, in the order they appear in text
        cards = []
        for pid in ordered_ids:
            card = product_map.get(pid)
            if card:
                card.pop("variant_colors", None)
                card.pop("variant_sizes", None)
                cards.append(card)

        if cards:
            return cards

    # Fallback: title-based matching from session history
    return await _extract_product_cards_by_title(text, session)


async def _build_product_map(session: Session | None) -> dict[str, dict] | None:
    """Scan session history for product_search/best_seller tool results
    and return a {product_id: product_dict} map.

    Later tool results overwrite earlier ones for the same product_id,
    so the most recent tool call takes priority.
    """
    if not session:
        logger.warning("[ProductCards] No session provided, cannot extract product cards")
        return None

    try:
        items = await session.get_items()
    except Exception as e:
        logger.warning("[ProductCards] Failed to read session history: %s", e)
        return None

    # Build call_id → tool_name mapping for product tools
    call_id_to_tool: dict[str, str] = {}
    # Build call_id → parsed products list (reverse order: later calls overwrite)
    call_ids_ordered: list[str] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type", "")

        if item_type == "function_call":
            name = item.get("name", "")
            call_id = item.get("call_id", "")
            if name in _PRODUCT_TOOL_NAMES and call_id:
                call_id_to_tool[call_id] = name

        elif item_type == "function_call_output":
            call_id = item.get("call_id", "")
            if call_id not in call_id_to_tool:
                continue
            call_ids_ordered.append(call_id)

    if not call_ids_ordered:
        return {}

    # Read product data for each call_id
    product_data: dict[str, list[dict]] = {}
    for item in items:
        if not isinstance(item, dict) or item.get("type") != "function_call_output":
            continue
        call_id = item.get("call_id", "")
        if call_id not in call_id_to_tool:
            continue
        output_str = item.get("output", "")
        try:
            output = json.loads(output_str)
            products = output.get("products", [])
            if products:
                product_data[call_id] = products
        except (json.JSONDecodeError, TypeError):
            logger.debug("[ProductCards] Failed to parse tool_result JSON for call_id=%s", call_id)

    if not product_data:
        return {}

    # Flatten into a single map; iterate in forward order so later
    # tool results naturally overwrite earlier ones for the same product_id
    product_map: dict[str, dict] = {}
    for call_id in call_ids_ordered:
        products = product_data.get(call_id, [])
        for p in products:
            pid = p.get("product_id", "")
            if pid:
                product_map[pid] = p

    return product_map


async def _extract_product_cards_by_title(text: str, session: Session | None) -> list[dict]:
    """Fallback: match product titles from session history against LLM text.

    Scans product_search/best_seller tool results in reverse order (most recent
    first) and returns cards for products whose title appears in the text.
    """
    product_map = await _build_product_map(session)
    if not product_map:
        return []

    text_lower = text.lower()
    cards = []
    for product_id, card in product_map.items():
        title = card.get("title", "")
        if title and title.lower() in text_lower:
            card.pop("variant_colors", None)
            card.pop("variant_sizes", None)
            cards.append(card)

    if cards:
        logger.info("[ProductCards] Title fallback matched %d product(s)", len(cards))
    return cards


async def extract_product_card_by_id(
    product_id: str,
    session: Session | None,
) -> dict | None:
    """从 session 历史中查找指定 product_id 的商品卡数据。

    遍历 session 历史中 product_search / best_seller 工具的
    function_call_output，在 products 列表中精准匹配 product_id。
    用于 HITL add_to_cart 事件发射时向前端提供商品卡数据。
    """
    if not session:
        logger.warning("[ProductCardByID] No session provided")
        return None

    try:
        items = await session.get_items()
    except Exception as e:
        logger.warning("[ProductCardByID] Failed to read session history: %s", e)
        return None

    # 构建 call_id → tool_name 映射（只关注商品类工具）
    call_id_to_tool: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "function_call":
            name = item.get("name", "")
            call_id = item.get("call_id", "")
            if name in _PRODUCT_TOOL_NAMES and call_id:
                call_id_to_tool[call_id] = name

    # 在商品类工具的 output 中查找匹配的 product_id
    for item in items:
        if not isinstance(item, dict) or item.get("type") != "function_call_output":
            continue
        call_id = item.get("call_id", "")
        if call_id not in call_id_to_tool:
            continue
        output_str = item.get("output", "")
        try:
            output = json.loads(output_str)
            products = output.get("products", [])
            for p in products:
                if p.get("product_id") == product_id:
                    logger.info(
                        "[ProductCardByID] Found card for product_id=%s in %s output",
                        product_id, call_id_to_tool[call_id],
                    )
                    p.pop("variant_colors", None)
                    p.pop("variant_sizes", None)
                    return p
        except (json.JSONDecodeError, TypeError):
            logger.debug(
                "[ProductCardByID] Failed to parse tool_result JSON for call_id=%s",
                call_id,
            )
            continue

    logger.info("[ProductCardByID] No card found for product_id=%s", product_id)
    return None


# Matches patterns like (ID: gid://shopify/Product/12345) or （ID: gid://shopify/Product/12345）
# Also handles backtick-wrapped variants: (ID: `gid://shopify/Product/12345`)
_ID_DISPLAY_PATTERN = re.compile(r"\s*[（\(]ID:\s*`?gid://shopify/Product/\d+`?[）\)]")


def _strip_product_ids(text: str) -> str:
    """Remove product ID markers from text before sending to frontend.

    Handles patterns like:
      **Product Name** (ID: gid://shopify/Product/12345)
    """
    return _ID_DISPLAY_PATTERN.sub("", text)


def sse_event(event_type: str, data: dict, session_id: str | None = None) -> str:
    """Format an SSE event and log it (event_type + data_json) for traceability.

    The log line is written to the `agents.sse_out` logger (logs/sse_out.log),
    one line per emitted event, so each query's full SSE output can be
    reconstructed by grepping `session=...`.
    """
    if session_id is not None:
        try:
            sse_out_logger.info(
                "[SSE] session=%s event=%s data=%s",
                session_id, event_type, json.dumps(data, ensure_ascii=False),
            )
        except Exception:
            pass
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"


def _truncate(text: str, max_len: int = 500) -> str:
    """Truncate text to max_len characters, appending '…' if truncated."""
    if len(text) <= max_len:
        return text
    return text[:max_len] + "…"
