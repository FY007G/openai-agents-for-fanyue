"""Tests for HITL infrastructure and local tool intent storage.

Covers:
1. extract_product_card_by_id — product card lookup from session history
2. ApprovalRequest.tool_output — schema validation (return_tool still uses HITL)
3. AgentContext new fields — ui_add_to_cart, ui_checkout
4. SSE event format validation
5. extract_product_card_by_id with best_seller tool
6. FunctionTool wrapper metadata
"""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agent_core.context import AgentContext
from src.api.schemas import ApprovalRequest, CartSyncRequest


# ── Helpers ──────────────────────────────────────────────────────────────


def _make_session_with_product_results(products_list):
    """Create a mock session whose get_items returns function_call + function_call_output items."""
    items = []
    call_id = "call_1"
    items.append({
        "type": "function_call",
        "name": "product_search",
        "call_id": call_id,
    })
    items.append({
        "type": "function_call_output",
        "call_id": call_id,
        "output": json.dumps({
            "found": True,
            "total_count": len(products_list),
            "products": products_list,
        }),
    })
    session = AsyncMock()
    session.get_items = AsyncMock(return_value=items)
    return session


# ── 1. extract_product_card_by_id ──────────────────────────────────────


@pytest.mark.asyncio
class TestExtractProductCardById:
    async def test_finds_matching_card(self):
        from src.api.streaming import extract_product_card_by_id

        products = [
            {"product_id": "gid://shopify/Product/100", "title": "Red Dress"},
            {"product_id": "gid://shopify/Product/200", "title": "Blue Shirt"},
        ]
        session = _make_session_with_product_results(products)
        result = await extract_product_card_by_id("gid://shopify/Product/100", session)
        assert result is not None
        assert result["product_id"] == "gid://shopify/Product/100"
        assert result["title"] == "Red Dress"

    async def test_returns_none_for_missing_product(self):
        from src.api.streaming import extract_product_card_by_id

        products = [
            {"product_id": "gid://shopify/Product/100", "title": "Red Dress"},
        ]
        session = _make_session_with_product_results(products)
        result = await extract_product_card_by_id("gid://shopify/Product/999", session)
        assert result is None

    async def test_returns_none_for_no_session(self):
        from src.api.streaming import extract_product_card_by_id

        result = await extract_product_card_by_id("gid://shopify/Product/100", None)
        assert result is None

    async def test_ignores_non_product_tools(self):
        from src.api.streaming import extract_product_card_by_id

        items = [
            {"type": "function_call", "name": "discount_query", "call_id": "call_d1"},
            {"type": "function_call_output", "call_id": "call_d1", "output": json.dumps({"discounts": []})},
        ]
        session = AsyncMock()
        session.get_items = AsyncMock(return_value=items)
        result = await extract_product_card_by_id("gid://shopify/Product/100", session)
        assert result is None

    async def test_handles_malformed_json(self):
        from src.api.streaming import extract_product_card_by_id

        items = [
            {"type": "function_call", "name": "product_search", "call_id": "call_bad"},
            {"type": "function_call_output", "call_id": "call_bad", "output": "not valid json"},
        ]
        session = AsyncMock()
        session.get_items = AsyncMock(return_value=items)
        result = await extract_product_card_by_id("gid://shopify/Product/100", session)
        assert result is None

    async def test_handles_empty_products_list(self):
        from src.api.streaming import extract_product_card_by_id

        session = _make_session_with_product_results([])
        result = await extract_product_card_by_id("gid://shopify/Product/100", session)
        assert result is None

    async def test_handles_session_get_items_error(self):
        from src.api.streaming import extract_product_card_by_id

        session = AsyncMock()
        session.get_items = AsyncMock(side_effect=Exception("DB error"))
        result = await extract_product_card_by_id("gid://shopify/Product/100", session)
        assert result is None

    async def test_searches_across_multiple_tool_outputs(self):
        from src.api.streaming import extract_product_card_by_id

        items = [
            {"type": "function_call", "name": "product_search", "call_id": "c1"},
            {"type": "function_call_output", "call_id": "c1",
             "output": json.dumps({"products": [{"product_id": "gid://shopify/Product/100", "title": "Red Dress"}]})},
            {"type": "function_call", "name": "best_seller", "call_id": "c2"},
            {"type": "function_call_output", "call_id": "c2",
             "output": json.dumps({"products": [{"product_id": "gid://shopify/Product/200", "title": "Blue Shirt"}]})},
        ]
        session = AsyncMock()
        session.get_items = AsyncMock(return_value=items)
        # Find product from first tool result
        result = await extract_product_card_by_id("gid://shopify/Product/100", session)
        assert result is not None
        assert result["title"] == "Red Dress"
        # Find product from second tool result
        result = await extract_product_card_by_id("gid://shopify/Product/200", session)
        assert result is not None
        assert result["title"] == "Blue Shirt"


# ── 2. ApprovalRequest.tool_output (return_tool still uses HITL) ────────


class TestApprovalRequestSchema:
    def test_tool_output_field_exists(self):
        req = ApprovalRequest(
            approval_id="abc-123",
            session_id="sess-1",
            shop_name="test.myshopify.com",
            decision="approve",
            tool_output={"cart_id": "gid://shopify/Cart/xxx", "summary": "Added"},
        )
        assert req.tool_output is not None
        assert req.tool_output["cart_id"] == "gid://shopify/Cart/xxx"

    def test_tool_output_defaults_to_none(self):
        req = ApprovalRequest(
            approval_id="abc-123",
            session_id="sess-1",
            shop_name="test.myshopify.com",
            decision="reject",
            rejection_reason="User cancelled",
        )
        assert req.tool_output is None


# ── 3. AgentContext new fields ─────────────────────────────────────────


class TestAgentContextNewFields:
    def test_ui_add_to_cart_default_empty_list(self):
        ctx = AgentContext()
        assert ctx.ui_add_to_cart == []

    def test_ui_checkout_default_none(self):
        ctx = AgentContext()
        assert ctx.ui_checkout is None

    def test_cart_snapshot_default_none(self):
        ctx = AgentContext()
        assert ctx.cart_snapshot is None

    def test_set_ui_add_to_cart(self):
        ctx = AgentContext()
        ctx.ui_add_to_cart.append({"product_id": "gid://shopify/Product/100", "selected_variant_id": None, "quantity": 1})
        assert len(ctx.ui_add_to_cart) == 1

    def test_set_ui_checkout(self):
        ctx = AgentContext()
        ctx.ui_checkout = {"discount_code": "SAVE10"}
        assert ctx.ui_checkout["discount_code"] == "SAVE10"

    def test_set_cart_snapshot(self):
        ctx = AgentContext()
        ctx.cart_snapshot = {"items": [{"variant_id": "v1", "title": "Item", "quantity": 1}], "item_count": 1}
        assert len(ctx.cart_snapshot["items"]) == 1

    def test_serialization_round_trip(self):
        """Verify new fields survive model_dump → AgentContext(**data)."""
        ctx = AgentContext(
            shop_name="test.myshopify.com",
            ui_add_to_cart=[{"product_id": "gid://shopify/Product/100", "selected_variant_id": "gid://shopify/ProductVariant/111", "quantity": 1}],
            ui_checkout={"discount_code": "SAVE10"},
            cart_snapshot={"items": [{"variant_id": "v1"}], "item_count": 1},
        )
        data = ctx.model_dump()
        restored = AgentContext(**data)
        assert len(restored.ui_add_to_cart) == 1
        assert restored.ui_add_to_cart[0]["product_id"] == "gid://shopify/Product/100"
        assert restored.ui_checkout["discount_code"] == "SAVE10"
        assert len(restored.cart_snapshot["items"]) == 1


# ── 4. SSE event format validation ────────────────────────────────────


class TestSSEEventFormat:
    def test_add_to_cart_event_format(self):
        from src.api.streaming import sse_event

        event = sse_event("add_to_cart", [{
            "product_id": "gid://shopify/Product/789",
            "selected_variant_id": "gid://shopify/ProductVariant/123",
            "quantity": 1,
            "product_card": {"product_id": "gid://shopify/Product/789", "title": "Wireless Headphones"},
        }])
        assert event.startswith("event: add_to_cart\n")
        data = json.loads(event.split("data: ")[1].strip())
        assert isinstance(data, list)
        assert len(data) == 1
        assert data[0]["product_id"] == "gid://shopify/Product/789"
        assert data[0]["selected_variant_id"] == "gid://shopify/ProductVariant/123"
        assert data[0]["quantity"] == 1
        assert data[0]["product_card"]["title"] == "Wireless Headphones"

    def test_add_to_cart_event_null_variant(self):
        from src.api.streaming import sse_event

        event = sse_event("add_to_cart", [{
            "product_id": "gid://shopify/Product/789",
            "selected_variant_id": None,
            "quantity": 1,
            "product_card": None,
        }])
        data = json.loads(event.split("data: ")[1].strip())
        assert data[0]["selected_variant_id"] is None
        assert data[0]["product_card"] is None

    def test_add_to_cart_event_multiple_items(self):
        from src.api.streaming import sse_event

        event = sse_event("add_to_cart", [
            {"product_id": "gid://shopify/Product/100", "selected_variant_id": None, "quantity": 1, "product_card": {"title": "Hat"}},
            {"product_id": "gid://shopify/Product/200", "selected_variant_id": "gid://shopify/ProductVariant/222", "quantity": 2, "product_card": {"title": "Scarf"}},
        ])
        data = json.loads(event.split("data: ")[1].strip())
        assert isinstance(data, list)
        assert len(data) == 2
        assert data[0]["product_id"] == "gid://shopify/Product/100"
        assert data[0]["product_card"]["title"] == "Hat"
        assert data[1]["quantity"] == 2
        assert data[1]["product_card"]["title"] == "Scarf"

    def test_checkout_event_format(self):
        from src.api.streaming import sse_event

        event = sse_event("checkout", {
            "discount_code": "SUMMER20",
        })
        assert event.startswith("event: checkout\n")
        data = json.loads(event.split("data: ")[1].strip())
        assert "cart_id" not in data
        assert data["discount_code"] == "SUMMER20"

    def test_product_cards_event_format(self):
        from src.api.streaming import sse_event

        card_data = {
            "cards": [{
                "product_id": "gid://shopify/Product/789",
                "title": "Wireless Headphones",
                "variants": [
                    {"variant_id": "gid://shopify/ProductVariant/123", "title": "Default", "price": "29.99", "in_stock": True}
                ],
            }],
        }
        event = sse_event("product_cards", card_data)
        data = json.loads(event.split("data: ")[1].strip())
        assert data["cards"][0]["product_id"] == "gid://shopify/Product/789"

    def test_approval_required_event_format(self):
        from src.api.streaming import sse_event

        event = sse_event("approval_required", {
            "approval_id": "uuid-001",
            "tool": "return_tool",
        })
        data = json.loads(event.split("data: ")[1].strip())
        assert data["tool"] == "return_tool"
        assert "arguments" not in data


# ── 5. extract_product_card_by_id with best_seller tool ───────────────


@pytest.mark.asyncio
class TestExtractProductCardBestSeller:
    async def test_finds_card_from_best_seller_output(self):
        from src.api.streaming import extract_product_card_by_id

        items = [
            {"type": "function_call", "name": "best_seller", "call_id": "c_bs"},
            {"type": "function_call_output", "call_id": "c_bs",
             "output": json.dumps({
                 "products": [
                     {"product_id": "gid://shopify/Product/300", "title": "Best Seller Item", "currency": "USD"},
                 ],
             })},
        ]
        session = AsyncMock()
        session.get_items = AsyncMock(return_value=items)

        result = await extract_product_card_by_id("gid://shopify/Product/300", session)
        assert result is not None
        assert result["title"] == "Best Seller Item"


# ── 6. FunctionTool wrapper metadata ──────────────────────────────────


class TestFunctionToolMetadata:
    """Verify the @function_tool decorators have correct metadata."""

    def test_add_to_cart_no_approval(self):
        from src.tools.add_to_cart import add_to_cart

        assert add_to_cart.needs_approval is False

    def test_add_to_cart_has_product_id_param(self):
        from src.tools.add_to_cart import add_to_cart

        schema = add_to_cart.params_json_schema
        props = schema.get("properties", {})
        assert "product_id" in props
        assert "variant_id" in props

    def test_checkout_no_approval(self):
        from src.tools.checkout import checkout

        assert checkout.needs_approval is False


# ── 7. CartSyncRequest schema ──────────────────────────────────────────


class TestCartSyncRequestSchema:
    def test_required_fields(self):
        req = CartSyncRequest(
            session_id="sess-1",
            shop_name="test.myshopify.com",
            cart_id="gid://shopify/Cart/abc",
        )
        assert req.session_id == "sess-1"
        assert req.cart_id == "gid://shopify/Cart/abc"
        assert req.cart_items == []
        assert req.variant_id is None

    def test_all_fields(self):
        req = CartSyncRequest(
            session_id="sess-1",
            shop_name="test.myshopify.com",
            cart_id="gid://shopify/Cart/abc",
            cart_items=[{"variant_id": "v1", "title": "Item", "quantity": 1}],
            variant_id="gid://shopify/ProductVariant/111",
        )
        assert len(req.cart_items) == 1
        assert req.variant_id == "gid://shopify/ProductVariant/111"
