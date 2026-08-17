"""Tests for product tool result slimming in session_input_callback path.

These tests cover the new module `src/agent_core/history_filter.py`, which
strips heavy display-only fields (description, image_url, handle, vendor,
sku) from `product_search` / `best_seller` tool outputs before they reach
the LLM. Session storage keeps full data, so product_cards SSE rendering
is unaffected.
"""
from __future__ import annotations

import json

from src.agent_core.history_filter import (
    PRODUCT_TOOL_NAMES,
    slim_product_output,
    slim_product_tool_results,
)


def _make_product(over: dict | None = None) -> dict:
    p = {
        "product_id": "gid://shopify/Product/123",
        "title": "Test Jacket",
        "currency": "USD",
        "image_url": "https://cdn.example.com/p.jpg",
        "vendor": "Acme",
        "handle": "test-jacket",
        "product_type": "Outerwear",
        "description": "<html>Long marketing copy that LLM does not need...</html>",
        "variants": [
            {
                "variant_id": "gid://shopify/ProductVariant/1",
                "title": "Red / M",
                "price": "79.00",
                "compareAtPrice": "120.00",
                "on_sale": True,
                "sku": "TJ-RM",
                "inventoryQuantity": 5,
                "in_stock": True,
            }
        ],
        "variant_colors": ["Red", "Blue"],
        "variant_sizes": ["S", "M", "L"],
    }
    if over:
        p.update(over)
    return p


def _make_tool_output(products: list[dict]) -> str:
    return json.dumps(
        {"found": True, "total_count": len(products), "products": products},
        ensure_ascii=False,
    )


# ── TestSlimProductOutput ───────────────────────────────────────────────────


class TestSlimProductOutput:
    def test_strips_heavy_fields_keeps_reasoning_fields(self):
        out = _make_tool_output([_make_product()])
        slimmed = json.loads(slim_product_output(out))
        p = slimmed["products"][0]

        # Kept
        assert p["product_id"] == "gid://shopify/Product/123"
        assert p["title"] == "Test Jacket"
        assert p["currency"] == "USD"
        assert p["product_type"] == "Outerwear"
        assert p["variant_colors"] == ["Red", "Blue"]
        assert p["variant_sizes"] == ["S", "M", "L"]

        # description is truncated, not stripped (long copy embeds the size chart)
        assert p["description"] == "<html>Long marketing copy that LLM does not need...</html>"
        # vendor is kept (multi-brand shops need it for brand filtering)
        assert p["vendor"] == "Acme"
        # Stripped
        assert "image_url" not in p
        assert "handle" not in p

    def test_strips_sku_from_variants(self):
        out = _make_tool_output([_make_product()])
        slimmed = json.loads(slim_product_output(out))
        v = slimmed["products"][0]["variants"][0]

        # Kept
        assert v["variant_id"] == "gid://shopify/ProductVariant/1"
        assert v["title"] == "Red / M"
        assert v["price"] == "79.00"
        assert v["compareAtPrice"] == "120.00"
        assert v["on_sale"] is True
        assert v["inventoryQuantity"] == 5
        assert v["in_stock"] is True

        # Stripped
        assert "sku" not in v

    def test_invalid_json_returns_original(self):
        original = "not json"
        assert slim_product_output(original) == original

    def test_non_product_shape_returns_original(self):
        original = json.dumps({"order_id": "#1001", "status": "shipped"})
        assert slim_product_output(original) == original

    def test_empty_products_returns_original(self):
        original = json.dumps({"found": False, "total_count": 0, "products": []})
        assert slim_product_output(original) == original

    def test_empty_string_returns_empty(self):
        assert slim_product_output("") == ""

    def test_preserves_top_level_metadata(self):
        out = _make_tool_output([
            _make_product(),
            _make_product(over={"product_id": "gid://shopify/Product/456"}),
        ])
        slimmed = json.loads(slim_product_output(out))
        assert slimmed["found"] is True
        assert slimmed["total_count"] == 2
        assert len(slimmed["products"]) == 2

    def test_multiple_variants_all_slimmed(self):
        p = _make_product(over={
            "variants": [
                {"variant_id": "v1", "title": "Red / S", "price": "79", "sku": "R-S",
                 "inventoryQuantity": 3, "in_stock": True},
                {"variant_id": "v2", "title": "Blue / M", "price": "79", "sku": "B-M",
                 "inventoryQuantity": 0, "in_stock": False},
            ]
        })
        slimmed = json.loads(slim_product_output(_make_tool_output([p])))
        vs = slimmed["products"][0]["variants"]
        assert len(vs) == 2
        for v in vs:
            assert "sku" not in v
            assert "variant_id" in v
            assert "in_stock" in v

    def test_description_truncated_to_200_chars(self):
        """Long description (with embedded size chart) should be truncated
        to 200 chars, not stripped — the size chart is reasoning-critical."""
        long_desc = "Size Guide S 30-45cm M 45-60cm L 60-75cm XL 75-90cm. " + "x" * 500
        p = _make_product(over={"description": long_desc})
        slimmed = json.loads(slim_product_output(_make_tool_output([p])))
        d = slimmed["products"][0]["description"]
        assert len(d) == 200
        # Head preserved (size chart)
        assert d.startswith("Size Guide S 30-45cm")
        # Tail dropped
        assert "x" * 500 not in d

    def test_short_description_preserved_unchanged(self):
        """Short description (<200 chars) should pass through verbatim."""
        p = _make_product(over={"description": "lightweight, waterproof"})
        slimmed = json.loads(slim_product_output(_make_tool_output([p])))
        assert slimmed["products"][0]["description"] == "lightweight, waterproof"

    def test_non_string_description_dropped(self):
        """If description is non-string (null/list), it is dropped silently."""
        p = _make_product(over={"description": None})
        slimmed = json.loads(slim_product_output(_make_tool_output([p])))
        assert "description" not in slimmed["products"][0]


# ── TestSlimProductToolResults ──────────────────────────────────────────────


class TestSlimProductToolResults:
    def _make_items(self) -> list[dict]:
        return [
            {"type": "message", "role": "user", "content": "show me jackets"},
            {"type": "function_call", "call_id": "call_1", "name": "product_search", "arguments": "{}"},
            {
                "type": "function_call_output",
                "call_id": "call_1",
                "output": _make_tool_output([_make_product()]),
            },
            {"type": "function_call", "call_id": "call_2", "name": "order_query", "arguments": "{}"},
            {
                "type": "function_call_output",
                "call_id": "call_2",
                "output": json.dumps({"order_id": "#1001", "status": "shipped"}),
            },
        ]

    def test_slims_product_search_output(self):
        items = self._make_items()
        slim_product_tool_results(items)

        product_out = json.loads(items[2]["output"])
        # description is truncated but present
        assert "description" in product_out["products"][0]
        assert "image_url" not in product_out["products"][0]
        assert product_out["products"][0]["title"] == "Test Jacket"

    def test_does_not_touch_non_product_tools(self):
        items = self._make_items()
        original_order_output = items[4]["output"]
        slim_product_tool_results(items)
        assert items[4]["output"] == original_order_output

    def test_preserves_item_envelope(self):
        items = self._make_items()
        slim_product_tool_results(items)
        # type / call_id / role etc. must survive
        assert items[2]["type"] == "function_call_output"
        assert items[2]["call_id"] == "call_1"

    def test_no_product_calls_is_noop(self):
        items = [
            {"type": "function_call", "call_id": "c1", "name": "order_query", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c1", "output": json.dumps({"order_id": "#1"})},
        ]
        slim_product_tool_results(items)
        assert items[1]["output"] == json.dumps({"order_id": "#1"})

    def test_handles_best_seller(self):
        assert "best_seller" in PRODUCT_TOOL_NAMES
        items = [
            {"type": "function_call", "call_id": "c1", "name": "best_seller", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c1", "output": _make_tool_output([_make_product()])},
        ]
        slim_product_tool_results(items)
        out = json.loads(items[1]["output"])
        # description truncated but present
        assert "description" in out["products"][0]
        assert "image_url" not in out["products"][0]

    def test_handles_invalid_output_gracefully(self):
        items = [
            {"type": "function_call", "call_id": "c1", "name": "product_search", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c1", "output": "not json"},
        ]
        slim_product_tool_results(items)
        # Invalid JSON → original preserved, no exception
        assert items[1]["output"] == "not json"

    def test_token_reduction_estimate(self):
        """Sanity: slimming should meaningfully reduce output size."""
        products = [
            _make_product(over={
                "product_id": f"gid://shopify/Product/{i}",
                "description": "<p>" + "x" * 2000 + "</p>",
            })
            for i in range(5)
        ]
        original = _make_tool_output(products)
        slimmed = slim_product_output(original)
        # Should be at least 60% smaller for description-heavy products
        reduction = 1 - len(slimmed) / len(original)
        assert reduction > 0.6, f"Expected >60% reduction, got {reduction:.1%}"

    def test_multiple_product_calls_all_slimmed(self):
        items = [
            {"type": "function_call", "call_id": "c1", "name": "product_search", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c1", "output": _make_tool_output([_make_product()])},
            {"type": "function_call", "call_id": "c2", "name": "best_seller", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c2", "output": _make_tool_output([_make_product()])},
        ]
        slim_product_tool_results(items)
        for idx in (1, 3):
            out = json.loads(items[idx]["output"])
            assert "description" in out["products"][0]
            assert "image_url" not in out["products"][0]
