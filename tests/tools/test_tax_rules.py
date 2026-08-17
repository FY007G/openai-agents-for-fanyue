"""Unit tests for src/tools/tax_rules.py.

Covers market-resolved path (three InclusiveTaxPricingStrategy values),
shop-level fallback, DRAFT market exclusion, priceInclusions=null, and
country-not-in-any-market fallback.
"""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agent_core.context import AgentContext
from src.tools.tax_rules import get_tax_rules


def _ctx(shop_name: str = "test-store") -> AgentContext:
    return AgentContext(shop_name=shop_name, session_id="s1")


def _wrap(ctx: AgentContext):
    w = MagicMock()
    w.context = ctx
    return w


def _invoke(country_code=None):
    payload = {}
    if country_code is not None:
        payload["country_code"] = country_code
    return json.dumps(payload)


# Sample markets data
MARKETS_WITH_CN_INCLUDES = [
    {"name": "China", "status": "ACTIVE", "price_inclusions": {
        "inclusive_tax_pricing_strategy": "INCLUDES_TAXES_IN_PRICE",
        "inclusive_duties_pricing_strategy": "ADD_DUTIES_AT_CHECKOUT",
    }, "country_codes": ["CN"]},
]

MARKETS_WITH_US_ADD = [
    {"name": "North America", "status": "ACTIVE", "price_inclusions": {
        "inclusive_tax_pricing_strategy": "ADD_TAXES_AT_CHECKOUT",
        "inclusive_duties_pricing_strategy": "ADD_DUTIES_AT_CHECKOUT",
    }, "country_codes": ["US", "CA"]},
]

MARKETS_WITH_EU_BASED_ON_COUNTRY = [
    {"name": "EU", "status": "ACTIVE", "price_inclusions": {
        "inclusive_tax_pricing_strategy": "INCLUDES_TAXES_IN_PRICE_BASED_ON_COUNTRY",
        "inclusive_duties_pricing_strategy": "ADD_DUTIES_AT_CHECKOUT",
    }, "country_codes": ["DE", "FR", "AT"]},
]

# DRAFT market — must be excluded (filtered by get_markets_with_tax already,
# but verify here that we don't accidentally hit it)
MARKETS_DRAFT_ONLY = [
    {"name": "Draft", "status": "DRAFT", "price_inclusions": {
        "inclusive_tax_pricing_strategy": "INCLUDES_TAXES_IN_PRICE",
    }, "country_codes": ["US"]},
]

# Cocococo11 real shape: China & International both have priceInclusions=null
MARKETS_NULL_PI = [
    {"name": "China", "status": "ACTIVE", "price_inclusions": None, "country_codes": ["CN"]},
    {"name": "International", "status": "ACTIVE", "price_inclusions": None,
     "country_codes": ["US", "JP", "AT"]},
]


class TestMarketResolved:
    @pytest.mark.asyncio
    async def test_includes_in_price(self):
        with patch("src.tools.tax_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_markets_with_tax = AsyncMock(return_value=MARKETS_WITH_CN_INCLUDES)
            client.get_shop_tax_inclusion = AsyncMock(return_value={
                "currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"})
            mock_get.return_value = client

            result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke("CN"))
            assert "already include tax" in result
            assert "resolved from market: China" in result
            # Market path does NOT mention tax_shipping (schema doesn't expose it)
            assert "Shipping is" not in result

    @pytest.mark.asyncio
    async def test_add_at_checkout(self):
        with patch("src.tools.tax_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_markets_with_tax = AsyncMock(return_value=MARKETS_WITH_US_ADD)
            client.get_shop_tax_inclusion = AsyncMock(return_value={
                "currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"})
            mock_get.return_value = client

            result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US"))
            assert "do not include tax" in result
            assert "calculated at checkout" in result
            assert "resolved from market: North America" in result

    @pytest.mark.asyncio
    async def test_includes_based_on_country(self):
        with patch("src.tools.tax_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_markets_with_tax = AsyncMock(return_value=MARKETS_WITH_EU_BASED_ON_COUNTRY)
            client.get_shop_tax_inclusion = AsyncMock(return_value={
                "currency_code": "EUR", "taxes_included": True, "tax_shipping": False, "weight_unit": "kg"})
            mock_get.return_value = client

            result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke("DE"))
            assert "include tax based on destination country" in result
            assert "resolved from market: EU" in result


class TestShopFallback:
    @pytest.mark.asyncio
    async def test_no_country_uses_shop(self):
        with patch("src.tools.tax_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_markets_with_tax = AsyncMock(return_value=MARKETS_WITH_CN_INCLUDES)
            client.get_shop_tax_inclusion = AsyncMock(return_value={
                "currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"})
            mock_get.return_value = client

            result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke(None))
            assert "resolved from shop" in result
            assert "Shipping is not taxed" in result
            assert "do not include tax" in result

    @pytest.mark.asyncio
    async def test_country_not_in_any_market_uses_shop(self):
        with patch("src.tools.tax_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_markets_with_tax = AsyncMock(return_value=MARKETS_WITH_CN_INCLUDES)
            client.get_shop_tax_inclusion = AsyncMock(return_value={
                "currency_code": "USD", "taxes_included": True, "tax_shipping": True, "weight_unit": "kg"})
            mock_get.return_value = client

            # BR not in any market → shop-level fallback
            result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke("BR"))
            assert "resolved from shop" in result
            assert "Shipping is taxed" in result
            assert "include tax" in result

    @pytest.mark.asyncio
    async def test_market_price_inclusions_null_falls_back_to_shop(self):
        """your-shop case: markets exist but priceInclusions=null → shop-level."""
        with patch("src.tools.tax_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_markets_with_tax = AsyncMock(return_value=MARKETS_NULL_PI)
            client.get_shop_tax_inclusion = AsyncMock(return_value={
                "currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"})
            mock_get.return_value = client

            result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke("CN"))
            assert "resolved from shop" in result
            assert "do not include tax" in result

    @pytest.mark.asyncio
    async def test_market_strategy_null_falls_back_to_shop(self):
        """priceInclusions object exists but inclusive_tax_pricing_strategy is
        null (schema allows inclusive_duties_pricing_strategy without tax
        strategy). Market path can't give a precise tax answer — fall through
        to shop-level so we can still answer tax_shipping."""
        markets = [
            {"name": "X", "status": "ACTIVE",
             "price_inclusions": {
                 "inclusive_tax_pricing_strategy": None,
                 "inclusive_duties_pricing_strategy": "ADD_DUTIES_AT_CHECKOUT",
             },
             "country_codes": ["US"]},
        ]
        with patch("src.tools.tax_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_markets_with_tax = AsyncMock(return_value=markets)
            client.get_shop_tax_inclusion = AsyncMock(return_value={
                "currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"})
            mock_get.return_value = client

            result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US"))
            assert "resolved from shop" in result
            assert "Shipping is not taxed" in result
            assert "resolved from market" not in result

    @pytest.mark.asyncio
    async def test_draft_market_excluded(self):
        """DRAFT market must not be used — should fall back to shop."""
        from src.external.shopify_client import ShopifyClient
        # Verify the parser inside ShopifyClient.get_markets_with_tax filters DRAFT.
        # We test the parsed result directly by constructing a real client and
        # patching _graphql_query to return DRAFT + ACTIVE markets.
        client = ShopifyClient("test.myshopify.com", "tok")

        draft_and_active = {
            "markets": {
                "nodes": [
                    {
                        "id": "g1", "name": "Draft", "type": "REGION", "status": "DRAFT",
                        "priceInclusions": {"inclusiveTaxPricingStrategy": "INCLUDES_TAXES_IN_PRICE"},
                        "regions": {"edges": [{"node": {"code": "US", "name": "United States"}}]},
                    },
                    {
                        "id": "g2", "name": "Active", "type": "REGION", "status": "ACTIVE",
                        "priceInclusions": None,
                        "regions": {"edges": [{"node": {"code": "DE", "name": "Germany"}}]},
                    },
                ]
            }
        }
        with patch.object(client, "_graphql_query", AsyncMock(return_value=draft_and_active)):
            parsed = await client.get_markets_with_tax()
            # DRAFT filtered out; only Active remains
            assert len(parsed) == 1
            assert parsed[0]["name"] == "Active"
            assert parsed[0]["status"] == "ACTIVE"
            # Clear cache so subsequent tests don't see cached value
            client._cache.pop("markets", None)


class TestErrorPaths:
    @pytest.mark.asyncio
    async def test_invalid_country_code(self):
        result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke("USA"))
        assert "not a valid ISO alpha-2 code" in result

    @pytest.mark.asyncio
    async def test_markets_unavailable_falls_back_to_shop(self):
        """If markets raises 403, fall back to shop-level."""
        from src.external.shopify_client import ShopifyAPIError

        with patch("src.tools.tax_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_markets_with_tax = AsyncMock(side_effect=ShopifyAPIError("forbidden", status_code=403))
            client.get_shop_tax_inclusion = AsyncMock(return_value={
                "currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"})
            mock_get.return_value = client

            result = await get_tax_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US"))
            assert "resolved from shop" in result
