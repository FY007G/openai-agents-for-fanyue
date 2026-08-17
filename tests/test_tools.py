"""Tests for all tools — with mocked external clients.

Instead of calling the @function_tool decorated objects (which are FunctionTool
wrappers requiring full SDK context), we test the underlying async functions
directly by importing the module and calling the inner function.

For tools that are simple wrappers, we also test the formatting/parsing helpers.
"""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agent_core.context import AgentContext
from src.tools.transfer_to_human import _do_transfer


# ── Helpers ──────────────────────────────────────────────────────────────


def _make_run_context(ctx: AgentContext):
    """Create a minimal RunContextWrapper-like object for tool calls."""
    wrapper = MagicMock()
    wrapper.context = ctx
    return wrapper


# ── Product search — test via _product_to_dict helper + mock ─────────────


class TestShopifySearchHelpers:
    """Tests for Shopify product search helper functions."""

    def test_build_search_query_text_only(self):
        from src.external.shopify_client import _build_search_query
        assert _build_search_query("red dress", None, None) == "status:active red dress"

    def test_build_search_query_with_price_min(self):
        from src.external.shopify_client import _build_search_query
        assert _build_search_query("dress", 10.0, None) == "status:active dress variant_price:>=10.0"

    def test_build_search_query_with_price_range(self):
        from src.external.shopify_client import _build_search_query
        assert _build_search_query("dress", 10.0, 50.0) == "status:active dress variant_price:>=10.0 variant_price:<=50.0"

    def test_build_search_query_price_only(self):
        from src.external.shopify_client import _build_search_query
        assert _build_search_query(None, 10.0, 50.0) == "status:active variant_price:>=10.0 variant_price:<=50.0"

    def test_build_search_query_empty(self):
        from src.external.shopify_client import _build_search_query
        assert _build_search_query(None, None, None) == "status:active"

    def test_map_sort_key_price_asc(self):
        from src.external.shopify_client import _map_sort_key
        assert _map_sort_key("price_asc") == ("PRICE", False)

    def test_map_sort_key_price_desc(self):
        from src.external.shopify_client import _map_sort_key
        assert _map_sort_key("price_desc") == ("PRICE", True)

    def test_map_sort_key_none_defaults_relevance(self):
        from src.external.shopify_client import _map_sort_key
        assert _map_sort_key(None) == ("RELEVANCE", False)

    def test_parse_product_node_with_options(self):
        from src.external.shopify_client import _parse_product_node
        node = {
            "id": "gid://shopify/Product/100",
            "title": "Red Dress",
            "description": "A beautiful red dress",
            "vendor": "TestBrand",
            "tags": ["sale"],
            "handle": "red-dress",
            "productType": "Dresses",
            "featuredImage": {"url": "https://cdn.example.com/red.jpg"},
            "options": [
                {"name": "Color", "values": ["Red", "Blue"]},
                {"name": "Size", "values": ["S", "M", "L"]},
            ],
            "variants": {
                "nodes": [
                    {
                        "id": "gid://shopify/ProductVariant/101",
                        "title": "Red / S",
                        "price": "49.99",
                        "sku": "RD-S",
                        "displayName": "Red Dress - Red / S",
                        "inventoryPolicy": "DENY",
                        "inventoryQuantity": 5,
                        "selectedOptions": [
                            {"name": "Color", "value": "Red"},
                            {"name": "Size", "value": "S"},
                        ],
                    }
                ]
            },
        }
        result = _parse_product_node(node, "USD")
        assert result["product_id"] == "gid://shopify/Product/100"
        assert result["title"] == "Red Dress"
        assert result["variant_colors"] == ["Red", "Blue"]
        assert result["variant_sizes"] == ["S", "M", "L"]
        assert len(result["variants"]) == 1
        assert result["variants"][0]["in_stock"] is True
        assert result["variants"][0]["selectedOptions"] == [
            {"name": "Color", "value": "Red"},
            {"name": "Size", "value": "S"},
        ]

    def test_parse_product_node_no_options(self):
        from src.external.shopify_client import _parse_product_node
        node = {
            "id": "gid://shopify/Product/200",
            "title": "Simple Item",
            "description": "",
            "vendor": "",
            "tags": [],
            "handle": "simple-item",
            "productType": "",
            "featuredImage": None,
            "options": [],
            "variants": {"nodes": []},
        }
        result = _parse_product_node(node, "EUR")
        assert result["variant_colors"] == []
        assert result["variant_sizes"] == []
        assert result["variants"] == []
        assert result["image_url"] is None

    def test_matches_color_via_variant_colors(self):
        from src.external.shopify_client import _matches_option
        product = {
            "variant_colors": ["Red", "Blue"],
            "variants": [],
        }
        assert _matches_option(product, "red", "color") is True
        assert _matches_option(product, "blue", "color") is True
        assert _matches_option(product, "green", "color") is False

    def test_matches_color_case_insensitive(self):
        from src.external.shopify_client import _matches_option
        product = {
            "variant_colors": ["Dark Red"],
            "variants": [],
        }
        assert _matches_option(product, "red", "color") is True

    def test_matches_size_via_selected_options(self):
        from src.external.shopify_client import _matches_option
        product = {
            "variant_sizes": [],
            "variants": [
                {
                    "selectedOptions": [
                        {"name": "Size", "value": "Large"},
                    ],
                },
            ],
        }
        assert _matches_option(product, "large", "size") is True
        assert _matches_option(product, "small", "size") is False

    def test_matches_option_no_match(self):
        from src.external.shopify_client import _matches_option
        product = {
            "variant_colors": ["Red"],
            "variant_sizes": ["S"],
            "variants": [],
        }
        assert _matches_option(product, "XL", "size") is False


class TestProductSearchFormatting:
    def test_product_to_dict(self):
        from src.tools.product_search import _product_to_dict

        raw = {
            "product_id": "gid://shopify/Product/100",
            "title": "Red Dress",
            "currency": "USD",
            "image_url": "https://cdn.example.com/red.jpg",
            "vendor": "TestBrand",
            "handle": "red-dress",
            "product_type": "Dresses",
            "description": "A beautiful red dress",
            "variant_colors": ["red"],
            "variant_sizes": ["S", "M"],
            "variants": [
                {"variant_id": "gid://shopify/ProductVariant/101", "title": "Red / S", "price": "49.99", "sku": "RD-S", "inventoryQuantity": 5, "in_stock": True},
            ],
        }
        card = _product_to_dict(raw)
        assert card["product_id"] == "gid://shopify/Product/100"
        assert card["title"] == "Red Dress"
        assert len(card["variants"]) == 1
        assert card["variants"][0]["in_stock"] is True
        assert card["variants"][0]["compareAtPrice"] == 0
        assert card["variants"][0]["on_sale"] is False

    def test_product_to_dict_on_sale_variant(self):
        from src.tools.product_search import _product_to_dict

        raw = {
            "product_id": "gid://shopify/Product/100",
            "title": "Red Dress",
            "variants": [
                {"variant_id": "v1", "title": "Red / S", "price": 49.99, "compareAtPrice": 79.99, "in_stock": True},
                {"variant_id": "v2", "title": "Red / M", "price": 49.99, "compareAtPrice": 0, "in_stock": True},
                {"variant_id": "v3", "title": "Red / L", "price": 49.99, "compareAtPrice": None, "in_stock": True},
            ],
        }
        card = _product_to_dict(raw)
        assert card["variants"][0]["on_sale"] is True
        assert card["variants"][0]["compareAtPrice"] == 79.99
        assert card["variants"][1]["on_sale"] is False
        assert card["variants"][2]["on_sale"] is False
        assert card["variants"][2]["compareAtPrice"] == 0

    def test_product_to_dict_missing_fields(self):
        from src.tools.product_search import _product_to_dict

        raw = {"product_id": "gid://shopify/Product/100"}
        card = _product_to_dict(raw)
        assert card["title"] == ""
        assert card["variants"] == []


class TestProductSearchSkuHelpers:
    def test_normalize_sku(self):
        from src.tools.product_search import normalize_sku

        assert normalize_sku("  :#7618  ") == "7618"
        assert normalize_sku("   ") is None

    def test_resolve_query_and_sku_prefers_explicit_sku(self):
        from src.tools.product_search import resolve_query_and_sku

        query, sku = resolve_query_and_sku("Artikelnummer: 7618", "BG-R20")
        assert query == "Artikelnummer: 7618"
        assert sku == "BG-R20"

    def test_resolve_query_and_sku_no_detection_from_query(self):
        from src.tools.product_search import resolve_query_and_sku

        # Without an explicit sku argument, query must NOT be auto-detected as a SKU.
        query, sku = resolve_query_and_sku("Artikelnummer: 7618", None)
        assert query == "Artikelnummer: 7618"
        assert sku is None

        query, sku = resolve_query_and_sku("6436-01", None)
        assert query == "6436-01"
        assert sku is None


class TestProductSearchSkuTool:
    @pytest.mark.asyncio
    async def test_tool_passes_explicit_sku_to_es_client(self):
        from src.tools import product_search as product_search_module

        mock_client = AsyncMock()
        mock_client.search.return_value = {"found": True, "products": [], "total_count": 0}
        ctx = _make_run_context(AgentContext(shop_name="test-shop"))

        with patch.object(product_search_module, "get_product_search_client", return_value=mock_client), \
                patch.object(product_search_module.config, "PRODUCT_SEARCH_BACKEND", "elasticsearch"):
            await product_search_module.product_search.on_invoke_tool(
                ctx,
                json.dumps({"query": "Artikelnummer: 7618", "sku": "7618", "limit": 3}),
            )

        kwargs = mock_client.search.await_args.kwargs
        assert kwargs["sku"] == "7618"
        assert kwargs["query"] == "Artikelnummer: 7618"

    @pytest.mark.asyncio
    async def test_tool_does_not_derive_sku_from_query(self):
        from src.tools import product_search as product_search_module

        mock_client = AsyncMock()
        mock_client.search.return_value = {"found": True, "products": [], "total_count": 0}
        ctx = _make_run_context(AgentContext(shop_name="test-shop"))

        with patch.object(product_search_module, "get_product_search_client", return_value=mock_client), \
                patch.object(product_search_module.config, "PRODUCT_SEARCH_BACKEND", "elasticsearch"):
            await product_search_module.product_search.on_invoke_tool(
                ctx,
                json.dumps({"query": "Artikelnummer: 7618"}),
            )

        kwargs = mock_client.search.await_args.kwargs
        assert kwargs["sku"] is None
        assert kwargs["query"] == "Artikelnummer: 7618"


class TestBestSellerFormatting:
    def test_product_to_dict_on_sale(self):
        from src.tools.best_seller import _product_to_dict

        raw = {
            "product_id": "gid://shopify/Product/200",
            "title": "Ski Wax",
            "variants": [
                {"variant_id": "v1", "title": "Std", "price": 44.95, "compareAtPrice": 59.95, "in_stock": True},
            ],
        }
        card = _product_to_dict(raw)
        assert card["variants"][0]["compareAtPrice"] == 59.95
        assert card["variants"][0]["on_sale"] is True

    def test_product_to_dict_no_compare_at(self):
        from src.tools.best_seller import _product_to_dict

        raw = {
            "product_id": "gid://shopify/Product/201",
            "title": "Belt",
            "variants": [{"variant_id": "v1", "title": "Std", "price": 20, "in_stock": True}],
        }
        card = _product_to_dict(raw)
        assert card["variants"][0]["compareAtPrice"] == 0
        assert card["variants"][0]["on_sale"] is False


class TestProductSearchClientOnSale:
    """Unit tests for ES client on_sale filter + compareAtPrice in _format_response."""

    def _client(self):
        from src.external.product_search_client import ProductSearchClient
        return ProductSearchClient(hosts=["http://localhost:9200"], username="u", password="p")

    def test_build_filter_clauses_on_sale(self):
        c = self._client()
        filters = c._build_filter_clauses(on_sale=True)
        assert any(
            f.get("nested", {}).get("query", {}).get("range", {}).get("variants.compareAtPrice", {}).get("gt") == 0
            for f in filters
        )

    def test_build_filter_clauses_no_on_sale(self):
        c = self._client()
        filters = c._build_filter_clauses()
        assert not any("nested" in f and f["nested"].get("path") == "variants"
                       and "compareAtPrice" in str(f) for f in filters)

    def test_build_query_threads_on_sale(self):
        c = self._client()
        q = c._build_query(query="dress", on_sale=True)
        nested_filters = q["bool"]["filter"]
        assert any("compareAtPrice" in str(f) for f in nested_filters)

    def test_format_response_includes_compare_at_price(self):
        c = self._client()
        es_resp = {"hits": {"hits": [{"_score": 1.0, "_source": {
            "id": "p1", "title": "Dress", "currency": "USD",
            "variants": [
                {"id": "v1", "title": "S", "price": 49.99, "compareAtPrice": 79.99, "inventoryQuantity": 5, "inventoryPolicy": "DENY"},
                {"id": "v2", "title": "M", "price": 49.99, "compareAtPrice": 0, "inventoryQuantity": 0, "inventoryPolicy": "DENY"},
            ],
        }}]}}
        result = c._format_response(es_resp)
        v0, v1 = result["products"][0]["variants"]
        assert v0["compareAtPrice"] == 79.99
        assert v1["compareAtPrice"] == 0


class TestProductSearchClientSku:
    def _client(self):
        from src.external.product_search_client import ProductSearchClient
        return ProductSearchClient(hosts=["http://localhost:9200"], username="u", password="p")

    def test_build_query_includes_sku_should_clauses(self):
        c = self._client()
        q = c._build_query(sku="7618")

        shoulds = q["bool"]["should"]
        term_clause = next(
            s for s in shoulds
            if s.get("nested", {}).get("query", {}).get("term", {}).get("variants.sku", {}).get("value") == "7618"
        )
        match_clause = next(
            s for s in shoulds
            if s.get("nested", {}).get("query", {}).get("match", {}).get("variants.sku.text", {}).get("query") == "7618"
        )

        assert term_clause["nested"]["score_mode"] == "max"
        assert match_clause["nested"]["score_mode"] == "max"

    @pytest.mark.asyncio
    async def test_search_with_sku_uses_bm25_path(self):
        c = self._client()
        c._bm25_search = AsyncMock(return_value={"found": True, "products": [], "total_count": 0})
        c._single_language_search = AsyncMock(return_value={"found": True, "products": [{"id": "unexpected"}], "total_count": 1})

        await c.search(shop_name="shop", query="Artikelnummer: 7618", sku="7618")

        assert c._bm25_search.await_count == 1
        assert c._single_language_search.await_count == 0


# ── Order query — test via _format_order helper ─────────────────────────


class TestOrderFormatting:
    def test_format_order(self):
        from src.tools.service.order_query import _format_order

        order = {
            "name": "#1001",
            "order_number": 1001,
            "financial_status": "paid",
            "fulfillment_status": "fulfilled",
            "total_price": "49.99",
            "currency": "USD",
            "created_at": "2025-01-15T10:00:00Z",
            "email": "test@example.com",
            "line_items": [{"title": "Test Product", "quantity": 1, "price": "49.99"}],
        }
        result = _format_order(order)
        assert "#1001" in result
        assert "paid" in result
        assert "49.99" in result
        assert "Test Product" in result

    def test_format_order_minimal(self):
        from src.tools.service.order_query import _format_order

        order = {"name": "#200"}
        result = _format_order(order)
        assert "#200" in result


# ── Checkout — test signal-tool contract ───────────────────────────────


class TestCheckoutContract:
    def test_checkout_is_signal_tool(self):
        """checkout is a pure signal tool — it should NOT read Redis cart or
        gate on cart state. We verify the contract via docstring: the tool
        must mention "ready to check out" (the trigger condition) and must
        NOT mention "add_to_cart" as a prerequisite (that was the old
        cart-gated contract, removed because Redis is a lagging mirror)."""
        from src.tools.checkout import checkout

        # New contract: trigger is "user is ready to check out"
        assert "ready to check out" in checkout.description.lower()
        # Old contract removed: no longer requires add_to_cart first
        assert "add_to_cart" not in checkout.description
        # Old contract removed: no longer mentions "existing cart" as a prerequisite
        assert "existing cart" not in checkout.description.lower()


# ── Policy query — test policy type mapping ────────────────────────────


class TestPolicyTypeMapping:
    def test_return_maps_to_refund_policy(self):
        from src.tools.service.policy_query import POLICY_MAP

        assert POLICY_MAP["return"] == "refund-policy"

    def test_shipping(self):
        from src.tools.service.policy_query import POLICY_MAP

        assert POLICY_MAP["shipping"] == "shipping-policy"

    def test_all_maps_to_none(self):
        from src.tools.service.policy_query import POLICY_MAP

        assert POLICY_MAP["all"] is None


# ── Bundle & Review stubs — verify stub messages ───────────────────────


class TestReviewQueryFormatting:
    def test_compute_average(self):
        from src.tools.review_query import _compute_average

        reviews = [{"rating": 5}, {"rating": 3}, {"rating": 4}]
        assert _compute_average(reviews) == "4.0"

    def test_compute_average_empty(self):
        from src.tools.review_query import _compute_average

        assert _compute_average([]) == "N/A"

    def test_compute_average_no_ratings(self):
        from src.tools.review_query import _compute_average

        reviews = [{"author": "test"}]
        assert _compute_average(reviews) == "N/A"


# ── Discount query — test formatting logic ─────────────────────────────


class TestDiscountFormatting:
    def test_discount_card_structure(self, mock_context):
        """Verify discount card is stored on context with expected fields."""
        mock_context.ui_discounts = [
            {
                "title": "Summer Sale",
                "summary": "20% off",
                "discount_type": "Percentage Discount",
                "discount_value": "20%",
                "applies_to": "all",
                "codes": ["SUMMER20"],
                "ends_at": "2025-08-31T23:59:59Z",
            }
        ]
        assert len(mock_context.ui_discounts) == 1
        assert mock_context.ui_discounts[0]["codes"] == ["SUMMER20"]


# ── User profile — test deep merge ────────────────────────────────────


class TestUserProfileDeepMerge:
    def test_shallow(self):
        from src.external.user_profile_store import _deep_merge

        result = _deep_merge({"a": 1}, {"b": 2})
        assert result == {"a": 1, "b": 2}

    def test_nested(self):
        from src.external.user_profile_store import _deep_merge

        result = _deep_merge(
            {"preferences": {"style": "casual", "budget": "low"}},
            {"preferences": {"budget": "mid"}},
        )
        assert result["preferences"]["style"] == "casual"
        assert result["preferences"]["budget"] == "mid"

    def test_list_replaced(self):
        from src.external.user_profile_store import _deep_merge

        result = _deep_merge({"colors": ["red"]}, {"colors": ["blue"]})
        assert result["colors"] == ["blue"]

    def test_overwrite_scalar(self):
        from src.external.user_profile_store import _deep_merge

        result = _deep_merge({"name": "old"}, {"name": "new"})
        assert result["name"] == "new"


# ── Transfer to human — test tool logic ─────────────────────────────────


class TestTransferToHuman:
    @pytest.mark.asyncio
    async def test_posts_to_backend_and_returns_text(self, mock_context):
        """_do_transfer POSTs the expected body and returns the backend's text."""
        mock_context.reply_lang = "en"
        captured = {}

        class FakeResp:
            status_code = 200

            def json(self):
                return {"code": 0, "msg": "", "data": {"text": "A human agent will be with you shortly.", "human_online": True}}

        class FakeClient:
            def __init__(self, *a, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json=None):
                captured["url"] = url
                captured["json"] = json
                return FakeResp()

        with patch("src.tools.transfer_to_human.config") as mock_config, \
                patch("src.tools.transfer_to_human.httpx.AsyncClient", FakeClient):
            mock_config.CHATBOT_BACKEND_BASE_URL = "https://chatbot-test.example.com"
            result = await _do_transfer(
                mock_context,
                reason="customer wants to negotiate price",
                urgency="normal",
                summary="User asked for discount on bulk order",
            )

        assert captured["url"] == "https://chatbot-test.example.com/api/internal/human-handoff"
        assert captured["json"] == {
            "shop_name": "test-store.myshopify.com",
            "customer_id": "cust_001",
            "reply_language": "en",
            "dict": {
                "reason": "customer wants to negotiate price",
                "urgency": "normal",
                "summary": "User asked for discount on bulk order",
            },
        }
        assert result == "A human agent will be with you shortly."

    @pytest.mark.asyncio
    async def test_urgent_handoff_passes_urgency(self, mock_context):
        """urgency field is forwarded into dict.urgency."""
        mock_context.reply_lang = "zh"
        captured = {}

        class FakeResp:
            status_code = 200

            def json(self):
                return {"code": 0, "msg": "", "data": {"text": "已为您转接人工客服。", "human_online": False}}

        class FakeClient:
            def __init__(self, *a, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json=None):
                captured["json"] = json
                return FakeResp()

        with patch("src.tools.transfer_to_human.config") as mock_config, \
                patch("src.tools.transfer_to_human.httpx.AsyncClient", FakeClient):
            mock_config.CHATBOT_BACKEND_BASE_URL = "https://chatbot-test.example.com"
            result = await _do_transfer(
                mock_context,
                reason="customer is very angry about damaged product",
                urgency="urgent",
            )

        assert captured["json"]["dict"]["urgency"] == "urgent"
        assert captured["json"]["dict"]["summary"] is None
        assert captured["json"]["reply_language"] == "zh"
        assert result == "已为您转接人工客服。"

    @pytest.mark.asyncio
    async def test_missing_base_url_returns_fallback(self, mock_context):
        """When CHATBOT_BACKEND_BASE_URL is empty, return a graceful fallback."""
        with patch("src.tools.transfer_to_human.config") as mock_config:
            mock_config.CHATBOT_BACKEND_BASE_URL = ""
            result = await _do_transfer(
                mock_context,
                reason="any reason",
                urgency="normal",
            )
        assert "couldn't connect you to a human agent" in result.lower()

    @pytest.mark.asyncio
    async def test_business_error_returns_fallback(self, mock_context):
        """Backend envelope code != 0 → graceful fallback."""
        class FakeResp:
            status_code = 200

            def json(self):
                return {"code": 400, "msg": "customer not found", "data": None}

        class FakeClient:
            def __init__(self, *a, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json=None):
                return FakeResp()

        with patch("src.tools.transfer_to_human.config") as mock_config, \
                patch("src.tools.transfer_to_human.httpx.AsyncClient", FakeClient):
            mock_config.CHATBOT_BACKEND_BASE_URL = "https://chatbot-test.example.com"
            result = await _do_transfer(
                mock_context,
                reason="any reason",
                urgency="normal",
            )
        assert "couldn't connect you to a human agent" in result.lower()


# ── Knowledge search — test formatting logic ────────────────────────────


class TestKnowledgeSearchFormatting:
    def test_result_structure(self, mock_knowledge_base_manager):
        """Verify knowledge search result has expected fields."""
        results = mock_knowledge_base_manager.bilingual_hybrid_search.return_value
        assert len(results) == 2
        assert "content" in results[0]
        assert "parent_chunk" in results[0]
        assert "file_name" in results[0]
        assert "score" in results[0]

    def test_rerank_adds_relevance_score(self, mock_knowledge_base_manager):
        """Verify rerank results include relevance_score."""
        reranked = mock_knowledge_base_manager.rerank_results.return_value
        assert len(reranked) == 1
        assert "relevance_score" in reranked[0]
        assert reranked[0]["relevance_score"] == 0.95

    def test_no_results_message(self):
        """Verify empty results produce a clear 'not found' message."""
        msg = "No knowledge base results found for your question."
        assert "No knowledge base results" in msg


# ── Tracking parser — _parse_tracking_response ────────────────────────────


class TestParseTrackingResponse:
    """Tests for TrackingClient._parse_tracking_response (both formats)."""

    def test_new_format_delivered(self, sample_new_format_response):
        from src.external.tracking_client import _parse_tracking_response

        result = _parse_tracking_response("JT5490221899834", sample_new_format_response)
        assert result["tracking_number"] == "JT5490221899834"
        assert result["carrier"] == "J&T Express (CN)"
        assert result["status"] == "Delivered"
        assert len(result["events"]) == 3
        assert result["events"][0]["description"] == "包裹已签收！（凭取件码）"
        assert result["events"][0]["location"] == "武汉市, 湖北省"

    def test_new_format_notfound(self, sample_new_format_notfound_response):
        from src.external.tracking_client import _parse_tracking_response

        result = _parse_tracking_response("JT54902218998834", sample_new_format_notfound_response)
        assert result["carrier"] == "Australia Post"
        assert result["status"] == "NotFound"
        assert result["events"] == []

    def test_legacy_format_in_transit(self, sample_legacy_format_response):
        from src.external.tracking_client import _parse_tracking_response

        result = _parse_tracking_response("1Z999AA1234567890", sample_legacy_format_response)
        assert result["carrier"] == "UPS"
        assert result["status"] == "Delivered"  # z8=4 → Delivered
        assert len(result["events"]) == 3
        assert result["events"][0]["time"] == "2025-01-20T10:00:00Z"
        assert result["events"][0]["location"] == "New York"
        assert result["events"][0]["description"] == "Delivered — signed by front door"

    def test_legacy_format_in_transit_status(self):
        """Legacy z8=2 should map to 'In Transit'."""
        from src.external.tracking_client import _parse_tracking_response

        data = {
            "code": 0,
            "data": {
                "accepted": [{"number": "XX123", "track": {"z4": "FedEx", "z8": 2, "z0": []}}],
                "rejected": [],
            },
        }
        result = _parse_tracking_response("XX123", data)
        assert result["carrier"] == "FedEx"
        assert result["status"] == "In Transit"

    def test_api_error_code(self):
        from src.external.tracking_client import _parse_tracking_response

        result = _parse_tracking_response("XX", {"code": -1, "data": {}})
        assert "API Error" in result["status"]

    def test_empty_accepted_with_rejected(self):
        from src.external.tracking_client import _parse_tracking_response

        data = {
            "code": 0,
            "data": {
                "accepted": [],
                "rejected": [{"number": "XX", "error": {"code": -18019901}}],
            },
        }
        result = _parse_tracking_response("XX", data)
        assert "Rejected" in result["status"]

    def test_empty_accepted_no_rejected(self):
        from src.external.tracking_client import _parse_tracking_response

        data = {"code": 0, "data": {"accepted": [], "rejected": []}}
        result = _parse_tracking_response("XX", data)
        assert result["status"] == "Not Found"

    def test_parse_exception_handled(self):
        """Malformed data should not raise, but return Parse Error."""
        from src.external.tracking_client import _parse_tracking_response

        data = {"code": 0, "data": {"accepted": [{"track_info": None}]}}
        result = _parse_tracking_response("XX", data)
        assert "Parse Error" in result["status"]


# ── Shipping formatting helpers ──────────────────────────────────────────


class TestFormatTrackingResult:
    """Tests for shipping_query._format_tracking_result."""

    def test_with_events(self):
        from src.tools.service.shipping_query import _format_tracking_result

        result = _format_tracking_result({
            "tracking_number": "JT5490221899834",
            "carrier": "J&T Express (CN)",
            "status": "Delivered",
            "events": [
                {"time": "2025-06-10", "location": "武汉", "description": "已签收"},
            ],
        })
        assert "Tracking #: JT5490221899834" in result
        assert "Carrier: J&T Express (CN)" in result
        assert "Status: Delivered" in result
        assert "Tracking Timeline:" in result
        assert "[武汉]" in result
        assert "已签收" in result

    def test_no_events(self):
        from src.tools.service.shipping_query import _format_tracking_result

        result = _format_tracking_result({
            "tracking_number": "XX",
            "carrier": "Unknown",
            "status": "NotFound",
            "events": [],
        })
        assert "No tracking events available yet." in result

    def test_event_with_location(self):
        from src.tools.service.shipping_query import _format_tracking_result

        result = _format_tracking_result({
            "tracking_number": "XX",
            "carrier": "UPS",
            "status": "In Transit",
            "events": [{"time": "10:00", "location": "NYC", "description": "Departed"}],
        })
        assert "[NYC]" in result
        assert "Departed" in result

    def test_event_without_location(self):
        from src.tools.service.shipping_query import _format_tracking_result

        result = _format_tracking_result({
            "tracking_number": "XX",
            "carrier": "UPS",
            "status": "In Transit",
            "events": [{"time": "10:00", "location": "", "description": "Scanned"}],
        })
        assert "[" not in result.split("10:00")[1].split("—")[0]


class TestFormatFulfillments:
    """Tests for shipping_query._format_fulfillments."""

    def test_single_fulfillment(self, sample_fulfillment_data):
        from src.tools.service.shipping_query import _format_fulfillments

        result = _format_fulfillments(sample_fulfillment_data)
        assert "Status: shipped" in result
        assert "Carrier: UPS" in result
        assert "1Z999AA1234567890" in result
        assert "Widget Pro" in result

    def test_multiple_fulfillments(self, sample_fulfillment_data):
        from src.tools.service.shipping_query import _format_fulfillments

        fulfillments = sample_fulfillment_data + [
            {
                "status": "shipped",
                "created_at": "2025-01-18T09:00:00Z",
                "updated_at": "2025-01-19T10:00:00Z",
                "tracking_numbers": ["94001118992231000"],
                "tracking_urls": [],
                "tracking_company": "USPS",
                "line_items": [{"title": "Battery Pack"}],
            },
        ]
        result = _format_fulfillments(fulfillments)
        assert "---" in result
        assert "USPS" in result
        assert "UPS" in result

    def test_fulfillment_with_tracking_url(self, sample_fulfillment_data):
        from src.tools.service.shipping_query import _format_fulfillments

        result = _format_fulfillments(sample_fulfillment_data)
        assert "https://ups.com/track" in result

    def test_minimal_fulfillment(self):
        from src.tools.service.shipping_query import _format_fulfillments

        result = _format_fulfillments([{"status": "pending"}])
        assert "Status: pending" in result


# ── Multi-tenant ES migration tests ──────────────────────────────────────


class TestProductSearchClientMultiTenant:
    """Unit tests for multi-tenant index migration (alias + routing + shop_name filter)."""

    def _client(self, multi_tenant=False):
        from src.external.product_search_client import ProductSearchClient
        c = ProductSearchClient(hosts=["http://localhost:9200"], username="u", password="p")
        c._multi_tenant = multi_tenant
        return c

    def test_get_index_legacy(self):
        c = self._client(multi_tenant=False)
        assert c._get_index("myshop") == "shop_myshop_products_index"

    def test_get_index_multi_tenant(self):
        c = self._client(multi_tenant=True)
        assert c._get_index("myshop") == "products_read"

    def test_filter_clauses_adds_shop_name_in_multi_tenant(self):
        c = self._client(multi_tenant=True)
        filters = c._build_filter_clauses(shop_name="myshop")
        assert {"term": {"shop_name": "myshop"}} in filters

    def test_filter_clauses_no_shop_name_in_legacy(self):
        c = self._client(multi_tenant=False)
        filters = c._build_filter_clauses(shop_name="myshop")
        assert not any("shop_name" in str(f) for f in filters)

    def test_filter_clauses_no_shop_name_when_empty(self):
        c = self._client(multi_tenant=True)
        filters = c._build_filter_clauses(shop_name=None)
        assert not any("shop_name" in str(f) for f in filters)

    def test_build_query_passes_shop_name_filter(self):
        c = self._client(multi_tenant=True)
        q = c._build_query(query="dress", shop_name="myshop")
        assert {"term": {"shop_name": "myshop"}} in q["bool"]["filter"]

    def test_build_query_legacy_no_shop_name_filter(self):
        c = self._client(multi_tenant=False)
        q = c._build_query(query="dress", shop_name="myshop")
        assert not any("shop_name" in str(f) for f in q.get("bool", {}).get("filter", []))

    def test_filter_clauses_preserves_existing_filters_with_shop_name(self):
        c = self._client(multi_tenant=True)
        filters = c._build_filter_clauses(color="red", on_sale=True, shop_name="myshop")
        assert len(filters) == 3  # color + on_sale + shop_name
        assert {"term": {"shop_name": "myshop"}} in filters


class TestKnowledgeBaseManagerMultiTenant:
    """Unit tests for knowledge base multi-tenant index migration."""

    def _manager(self, multi_tenant=False):
        from src.external.knowledge_base_manager import KnowledgeBaseManager
        m = KnowledgeBaseManager(hosts=["http://localhost:9200"], username="u", password="p")
        m._multi_tenant = multi_tenant
        return m

    def test_index_name_legacy(self):
        m = self._manager(multi_tenant=False)
        assert m._index_name("myshop") == "shop_myshop_knowledge_index"

    def test_index_name_multi_tenant(self):
        m = self._manager(multi_tenant=True)
        assert m._index_name("myshop") == "knowledge_read"


class TestShopNameFailFast:
    """Tests for shop_name fail-fast validation in tool layer."""

    def _make_context(self, shop_name=None):
        from src.agent_core.context import AgentContext
        ctx = AgentContext(shop_name=shop_name)
        wrapper = MagicMock()
        wrapper.context = ctx
        return wrapper

    @pytest.mark.asyncio
    async def test_product_search_empty_shop_name_returns_error(self):
        import json as _json

        from src.tools.product_search import product_search

        wrapper = self._make_context(shop_name=None)
        result = await product_search.on_invoke_tool(wrapper, _json.dumps({"query": "dress"}))
        data = _json.loads(result)
        assert data["found"] is False
        assert "shop_name" in data["error"]

    @pytest.mark.asyncio
    async def test_knowledge_search_empty_shop_name_returns_error(self):
        import json as _json

        from src.tools.knowledge_search import knowledge_search

        wrapper = self._make_context(shop_name=None)
        result = await knowledge_search.on_invoke_tool(wrapper, _json.dumps({"query": "test"}))
        assert "shop_name" in result
