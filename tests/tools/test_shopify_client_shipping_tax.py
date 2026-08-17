"""Unit tests for the 3 new ShopifyClient methods (get_shipping_zones,
get_shop_tax_inclusion, get_markets_with_tax) — focused on caching,
single-flight, parsing, and DRAFT filtering. Uses fixtures from
tests/fixtures/shopify_explore/.
"""
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.external.shopify_client import ShopifyAPIError, ShopifyClient

FIXTURES = Path(__file__).parent.parent / "fixtures" / "shopify_explore"


def _load(name: str):
    with open(FIXTURES / name) as f:
        return json.load(f)


class TestGetShippingZones:
    @pytest.mark.asyncio
    async def test_parses_shipping_zones_fixture(self):
        """Drive against your-shop's real shipping_zones.json fixture."""
        client = ShopifyClient("test.myshopify.com", "tok")
        fixture = _load("shipping_zones.json")
        with patch.object(client, "_get", AsyncMock(return_value=fixture)):
            zones = await client.get_shipping_zones()
            assert len(zones) == 2
            names = {z["name"] for z in zones}
            assert names == {"Domestic", "International"}
            # Domestic has 2 weight_based rates
            dom = next(z for z in zones if z["name"] == "Domestic")
            assert len(dom["weight_based_shipping_rates"]) == 2
            assert dom["weight_based_shipping_rates"][0]["price"] == "0.73"
            # CN country in Domestic has provinces[]
            cn = next(c for c in dom["countries"] if c["code"] == "CN")
            assert len(cn["provinces"]) > 0
            client._cache.clear()

    @pytest.mark.asyncio
    async def test_caches_within_ttl(self):
        client = ShopifyClient("test.myshopify.com", "tok")
        fixture = _load("shipping_zones.json")
        mock_get = AsyncMock(return_value=fixture)
        with patch.object(client, "_get", mock_get):
            await client.get_shipping_zones()
            await client.get_shipping_zones()
            # Second call should hit cache — only one upstream call
            assert mock_get.call_count == 1
        client._cache.clear()


class TestGetShopTaxInclusion:
    @pytest.mark.asyncio
    async def test_parses_shop_graphql_fixture(self):
        client = ShopifyClient("test.myshopify.com", "tok")
        fixture = _load("shop_graphql.json")
        with patch.object(client, "_graphql_query", AsyncMock(return_value=fixture.get("data", {}))):
            info = await client.get_shop_tax_inclusion()
            assert info["currency_code"] == "USD"
            assert info["taxes_included"] is False
            assert info["tax_shipping"] is False
        client._cache.clear()

    @pytest.mark.asyncio
    async def test_handles_missing_weight_unit(self):
        """shop.weightUnit may be missing on older shops — default to 'kg'."""
        client = ShopifyClient("test.myshopify.com", "tok")
        data = {"shop": {"currencyCode": "USD", "taxesIncluded": True, "taxShipping": False}}
        with patch.object(client, "_graphql_query", AsyncMock(return_value=data)):
            info = await client.get_shop_tax_inclusion()
            assert info["weight_unit"] == "kg"
        client._cache.clear()


class TestGetMarketsWithTax:
    @pytest.mark.asyncio
    async def test_filters_draft_markets(self):
        """DRAFT markets must be excluded even when they're the only ones with priceInclusions."""
        client = ShopifyClient("test.myshopify.com", "tok")
        data = _load("markets_full.json").get("data", {})
        with patch.object(client, "_graphql_query", AsyncMock(return_value=data)):
            markets = await client.get_markets_with_tax()
            # your-shop has 4 markets, 2 DRAFT (北美, 市场1) — must be excluded
            assert len(markets) == 2
            for m in markets:
                assert m["status"] == "ACTIVE"
            # China and International both have price_inclusions=None
            for m in markets:
                assert m["price_inclusions"] is None
        client._cache.clear()

    @pytest.mark.asyncio
    async def test_parses_region_codes(self):
        """Markets with regions should produce country_codes list."""
        client = ShopifyClient("test.myshopify.com", "tok")
        # Use markets_regions_with_code fixture which has actual codes
        data = _load("markets_regions_with_code.json").get("data", {})
        # The fixture doesn't have status field — add it for the parser
        for m in data.get("markets", {}).get("nodes", []):
            m.setdefault("status", "ACTIVE")
            m.setdefault("type", "REGION")
            m.setdefault("priceInclusions", None)
        with patch.object(client, "_graphql_query", AsyncMock(return_value=data)):
            markets = await client.get_markets_with_tax()
            # At least one market should have country codes
            assert any(len(m["country_codes"]) > 0 for m in markets)
            # China market should have CN
            cn_market = next((m for m in markets if m["name"] == "China"), None)
            assert cn_market is not None
            assert "CN" in cn_market["country_codes"]
        client._cache.clear()

    @pytest.mark.asyncio
    async def test_negative_cache_on_403(self):
        """First 403 raises and writes 1h negative marker; subsequent calls
        within the hour short-circuit without calling upstream."""
        client = ShopifyClient("test.myshopify.com", "tok")
        call_count = 0

        async def _fail(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            raise ShopifyAPIError("forbidden", status_code=403)

        with patch.object(client, "_graphql_query", side_effect=_fail):
            # First call raises
            with pytest.raises(ShopifyAPIError):
                await client.get_markets_with_tax()
            # Second call also raises but should NOT call upstream again
            # (markets_negative cache short-circuits inside factory)
            # NOTE: _cached() has 5min positive cache on the result, but since
            # the factory raises, no positive cache is written. The next call
            # enters _cached() → factory() → sees markets_negative → raises
            # without calling _graphql_query.
            with pytest.raises(ShopifyAPIError):
                await client.get_markets_with_tax()
            assert call_count == 1, "Negative cache should prevent second upstream call"
        client._cache.clear()

    @pytest.mark.asyncio
    async def test_single_flight_concurrent(self):
        """Two concurrent calls to the same cold key share one upstream call."""
        client = ShopifyClient("test.myshopify.com", "tok")
        call_count = 0

        async def _slow(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            await asyncio.sleep(0.05)
            return {"shop": {"currencyCode": "USD", "taxesIncluded": False, "taxShipping": False}}

        with patch.object(client, "_graphql_query", side_effect=_slow):
            results = await asyncio.gather(
                client.get_shop_tax_inclusion(),
                client.get_shop_tax_inclusion(),
                client.get_shop_tax_inclusion(),
            )
            assert call_count == 1, "Concurrent cold-cache calls should single-flight"
            assert all(r["currency_code"] == "USD" for r in results)
        client._cache.clear()
