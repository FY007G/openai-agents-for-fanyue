"""Slim product tool results before sending to the LLM.

The SDK calls `session_input_callback(history, new_input)` every turn to
produce the input list sent to the model. Session storage keeps the full
tool output (so streaming.py / HITL can still render product_cards SSE
with images, descriptions, handles, etc.); this module strips fields the
LLM does not need for reasoning, lowering per-turn input token cost.

Only `product_search` and `best_seller` outputs are slimmed. Other tool
results pass through unchanged.
"""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)
trace_detail_logger = logging.getLogger("agents.trace_detail")

# Tools whose JSON output contains a `products` list we know how to slim.
PRODUCT_TOOL_NAMES: frozenset[str] = frozenset({"product_search", "best_seller"})

# Per-variant fields kept for LLM reasoning. Stripped: sku (variant_id is the
# canonical reference).
_VARIANT_KEEP: tuple[str, ...] = (
    "variant_id",
    "title",
    "price",
    "compareAtPrice",
    "on_sale",
    "inventoryQuantity",
    "in_stock",
)

# Per-product fields kept for LLM reasoning.
# description is truncated (not stripped) — long marketing copy often embeds
# the size chart / key features the LLM needs to recommend a size.
# vendor is kept — multi-brand shops rely on it for brand filtering / brand
# mentions in recommendations.
# Stripped: image_url (frontend only), handle (frontend only).
_PRODUCT_KEEP: tuple[str, ...] = (
    "product_id",
    "title",
    "currency",
    "product_type",
    "vendor",
    "variants",
    "variant_colors",
    "variant_sizes",
)

# Truncate description to this many chars before sending to the LLM. Long
# marketing copy embeds the size chart (S 30-45cm / 3-7kg ...), which the
# LLM needs to recommend a size; the tail is repetitive marketing.
_DESCRIPTION_MAX_CHARS = 200


def _slim_variant(v: dict[str, Any]) -> dict[str, Any]:
    return {k: v.get(k) for k in _VARIANT_KEEP}


def _slim_product(p: dict[str, Any]) -> dict[str, Any]:
    slimmed: dict[str, Any] = {k: p.get(k) for k in _PRODUCT_KEEP if k != "variants"}
    description = p.get("description")
    if isinstance(description, str) and description:
        slimmed["description"] = description[:_DESCRIPTION_MAX_CHARS]
    slimmed["variants"] = [_slim_variant(v) for v in p.get("variants", [])]
    return slimmed


def slim_product_output(output_str: str) -> str:
    """Parse a product tool's JSON output and return a slimmed JSON string.

    If parsing fails or the shape doesn't match, return the original string
    unchanged — never block the LLM input on a slimming error.
    """
    if not output_str:
        return output_str
    try:
        data = json.loads(output_str)
    except (json.JSONDecodeError, TypeError):
        return output_str
    if not isinstance(data, dict):
        return output_str
    products = data.get("products")
    if not isinstance(products, list) or not products:
        return output_str
    try:
        data["products"] = [_slim_product(p) for p in products]
    except Exception as e:
        logger.debug("[HistoryFilter] slim failed, returning original: %s", e)
        return output_str
    return json.dumps(data, ensure_ascii=False)


def slim_product_tool_results(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Scan input items for product tool calls and slim their outputs in place.

    Returns the same list (mutated). Items whose tool name is not in
    PRODUCT_TOOL_NAMES are left untouched.
    """
    # First pass: collect call_ids belonging to product tools
    product_call_ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "function_call":
            name = item.get("name", "")
            call_id = item.get("call_id", "")
            if name in PRODUCT_TOOL_NAMES and call_id:
                product_call_ids.add(call_id)

    if not product_call_ids:
        return items

    # Second pass: slim matching function_call_output, track byte savings
    total_original_bytes = 0
    total_slimmed_bytes = 0
    slimmed_count = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "function_call_output":
            call_id = item.get("call_id", "")
            if call_id in product_call_ids:
                original = item.get("output", "")
                if isinstance(original, str):
                    slimmed = slim_product_output(original)
                    if slimmed != original:
                        total_original_bytes += len(original)
                        total_slimmed_bytes += len(slimmed)
                        slimmed_count += 1
                    item["output"] = slimmed

    if slimmed_count and total_original_bytes > 0:
        reduction = 1 - total_slimmed_bytes / total_original_bytes
        trace_detail_logger.info(
            "[HistoryFilter] slimmed product tool results: count=%d bytes=%d→%d (-%d, %.0f%%)",
            slimmed_count,
            total_original_bytes,
            total_slimmed_bytes,
            total_original_bytes - total_slimmed_bytes,
            reduction * 100,
        )
    return items
