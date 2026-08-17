"""Unit tests for src/tools/shipping_rules.py.

Drives parsing/formatting logic with fixture-style data (your-shop shipping_zones
+ a constructed multi-zone case). Mocks ShopifyClient.get_shipping_zones /
get_shop_tax_inclusion only.
"""
import json
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agent_core.context import AgentContext
from src.tools.shipping_rules import (
    _collect_country_provinces,
    _find_dp_zone_for_selected_zone,
    _fmt_price_condition,
    _fmt_weight_condition,
    _normalize_country_code,
    _parse_decimal,
    _select_zone,
    get_shipping_rules,
)


def _ctx(shop_name: str = "test-store") -> AgentContext:
    return AgentContext(shop_name=shop_name, session_id="s1")


def _wrap(ctx: AgentContext):
    w = MagicMock()
    w.context = ctx
    return w


def _invoke(country_code, province=None):
    """Serialize tool input as JSON string (SDK on_invoke_tool contract)."""
    payload = {"country_code": country_code}
    if province is not None:
        payload["province"] = province
    return json.dumps(payload)


# Fixture data: simplified your-shop shipping_zones
COCO_ZONES = [
    {
        "id": 1, "name": "Domestic",
        "countries": [{
            "code": "CN", "name": "China",
            "provinces": [
                {"code": "AH", "name": "Anhui"},
                {"code": "BJ", "name": "Beijing"},
                {"code": "GD", "name": "Guangdong"},
                {"code": "SH", "name": "Shanghai"},
            ],
        }],
        "price_based_shipping_rates": [],
        "weight_based_shipping_rates": [
            {"name": "Standard", "price": "0.73", "weight_low": 0.0, "weight_high": 5.0},
            {"name": "Heavy Goods Shipping", "price": "1.47", "weight_low": 5.0001, "weight_high": 25.0},
        ],
        "carrier_shipping_rate_providers": [],
    },
    {
        "id": 2, "name": "International",
        "countries": [
            {"code": "US", "name": "United States", "provinces": []},
            {"code": "JP", "name": "Japan", "provinces": [
                {"code": "JP-13", "name": "Tokyo"},
                {"code": "JP-27", "name": "Osaka"},
            ]},
            {"code": "AT", "name": "Austria", "provinces": []},
        ],
        "price_based_shipping_rates": [],
        "weight_based_shipping_rates": [],
        "carrier_shipping_rate_providers": [],
    },
]

# Multi-zone same-country case: two zones both list US, one at province level (CA),
# one at country level (provinces empty). Tests priority.
MULTI_ZONE_US = [
    {
        "id": 10, "name": "US-CA-Only",
        "countries": [{
            "code": "US", "name": "United States",
            "provinces": [{"code": "CA", "name": "California"}],
        }],
        "price_based_shipping_rates": [
            {"name": "CA Flat", "price": "5.00", "min_subtotal": None, "max_subtotal": None},
        ],
        "weight_based_shipping_rates": [],
        "carrier_shipping_rate_providers": [],
    },
    {
        "id": 11, "name": "US-Countrywide",
        "countries": [{
            "code": "US", "name": "United States", "provinces": [],
        }],
        "price_based_shipping_rates": [
            {"name": "US Flat", "price": "10.00", "min_subtotal": None, "max_subtotal": None},
        ],
        "weight_based_shipping_rates": [],
        "carrier_shipping_rate_providers": [],
    },
]


class TestNormalizeCountry:
    def test_uppercases(self):
        assert _normalize_country_code("us") == "US"

    def test_strips_whitespace(self):
        assert _normalize_country_code("  JP ") == "JP"

    def test_rejects_three_letter(self):
        assert _normalize_country_code("USA") is None

    def test_rejects_empty(self):
        assert _normalize_country_code("") is None
        assert _normalize_country_code(None) is None

    def test_rejects_non_alpha(self):
        assert _normalize_country_code("U1") is None


class TestParseDecimal:
    def test_valid(self):
        assert _parse_decimal("0.73") == Decimal("0.73")

    def test_empty(self):
        assert _parse_decimal(None) is None
        assert _parse_decimal("") is None

    def test_invalid(self):
        assert _parse_decimal("abc") is None


class TestPriceCondition:
    def test_no_bounds(self):
        rate = {"min_subtotal": None, "max_subtotal": None}
        assert _fmt_price_condition(rate, "USD") == ""

    def test_max_only(self):
        rate = {"min_subtotal": None, "max_subtotal": "50"}
        assert _fmt_price_condition(rate, "USD") == "order subtotal under $50.00 USD"

    def test_min_only(self):
        rate = {"min_subtotal": "50", "max_subtotal": None}
        assert _fmt_price_condition(rate, "USD") == "order subtotal $50.00 USD or above"

    def test_min_max(self):
        rate = {"min_subtotal": "50", "max_subtotal": "100"}
        assert _fmt_price_condition(rate, "USD") == "order subtotal $50.00 USD-$100.00 USD"


class TestWeightCondition:
    def test_no_bounds(self):
        rate = {"weight_low": None, "weight_high": None}
        assert _fmt_weight_condition(rate, "kg") == ""

    def test_range(self):
        rate = {"weight_low": 0.0, "weight_high": 5.0}
        assert _fmt_weight_condition(rate, "kg") == "weight 0-5 kg"

    def test_high_only(self):
        rate = {"weight_low": None, "weight_high": 5.0}
        assert _fmt_weight_condition(rate, "kg") == "weight under 5 kg"

    def test_low_only(self):
        rate = {"weight_low": 5.0, "weight_high": None}
        assert _fmt_weight_condition(rate, "lb") == "weight 5 lb or above"


class TestCollectProvinces:
    def test_merges_provinces_across_zones(self):
        # CN provinces across two zones should merge
        zones = [
            {"countries": [{"code": "CN", "provinces": [{"code": "GD", "name": "Guangdong"}]}]},
            {"countries": [{"code": "CN", "provinces": [{"code": "SH", "name": "Shanghai"}]}]},
        ]
        merged = _collect_country_provinces(zones, "CN")
        codes = {p["code"] for p in merged}
        assert codes == {"GD", "SH"}

    def test_dedupes_by_code(self):
        zones = [
            {"countries": [{"code": "CN", "provinces": [{"code": "GD", "name": "Guangdong"}]}]},
            {"countries": [{"code": "CN", "provinces": [{"code": "GD", "name": "Guangdong"}]}]},
        ]
        merged = _collect_country_provinces(zones, "CN")
        assert len(merged) == 1


class TestSelectZone:
    def test_country_level_match(self):
        # US in International zone has empty provinces[] → country-level match
        zones, names = _select_zone(COCO_ZONES, "US", None)
        assert len(zones) == 1
        assert zones[0]["name"] == "International"
        assert "International" in names

    def test_province_level_beats_country_level(self):
        # US-CA-Only lists CA explicitly; should win over US-Countrywide
        zones, names = _select_zone(MULTI_ZONE_US, "US", "CA")
        assert len(zones) == 1
        assert zones[0]["name"] == "US-CA-Only"
        # names must list ONLY the selected zone, not all zones with US
        assert names == ["US-CA-Only"]
        assert "US-Countrywide" not in names

    def test_country_level_when_province_unresolved(self):
        # Province code None → country-level match
        zones, names = _select_zone(MULTI_ZONE_US, "US", None)
        assert len(zones) == 1
        assert zones[0]["name"] == "US-Countrywide"
        assert names == ["US-Countrywide"]
        assert "US-CA-Only" not in names

    def test_ships_to_province_false(self):
        # US-Countrywide has empty provinces; US-CA-Only lists only CA.
        # If customer asks for NY (not listed), neither zone matches at
        # province level; US-Countrywide has empty provinces[] so country-level
        # match applies. To force shipsToProvince=False, we need a country
        # that only appears in a zone with provinces NOT including the customer's.
        zones = [
            {"name": "Z1", "countries": [{"code": "US", "provinces": [
                {"code": "CA", "name": "California"}]}]},
        ]
        selected, names = _select_zone(zones, "US", "NY")
        assert selected == []  # province NY not covered
        assert names == ["Z1"]

    def test_country_not_in_any_zone(self):
        zones = [{"name": "Z1", "countries": [{"code": "US", "provinces": []}]}]
        selected, names = _select_zone(zones, "DE", None)
        assert selected == []
        assert names == []


class TestGetShippingRulesTool:
    """End-to-end tool tests with mocked ShopifyClient."""

    @pytest.mark.asyncio
    async def test_domestic_with_weight_rates(self):
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=COCO_ZONES)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("CN", None))
            assert "Shipping to CN" in result
            assert "Standard: $0.73 USD" in result
            assert "weight 0-5 kg" in result
            assert "Heavy Goods Shipping: $1.47 USD" in result

    @pytest.mark.asyncio
    async def test_international_no_rates(self):
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=COCO_ZONES)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("AT", None))
            assert "Shipping to AT" in result
            assert "rates are shown at checkout" in result

    @pytest.mark.asyncio
    async def test_does_not_ship_to_country(self):
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=COCO_ZONES)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("BR", None))
            assert "We don't ship to BR" in result

    @pytest.mark.asyncio
    async def test_province_resolution_jp_tokyo(self):
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=COCO_ZONES)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("JP", "东京"))
            # JP is in International zone with empty rates → "rates shown at checkout"
            assert "Shipping to JP" in result
            assert "province: JP-13" in result
            assert "rates are shown at checkout" in result

    @pytest.mark.asyncio
    async def test_unrecognized_province_returns_list(self):
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=COCO_ZONES)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("CN", "Atlantis"))
            assert "Couldn't recognize 'Atlantis'" in result
            # Should include known provinces in the list
            assert "Guangdong" in result or "Beijing" in result

    @pytest.mark.asyncio
    async def test_invalid_country_code(self):
        result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("USA", None))
        assert "not a valid ISO alpha-2 code" in result

    @pytest.mark.asyncio
    async def test_scope_missing_403(self):
        from src.external.shopify_client import ShopifyAPIError

        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(side_effect=ShopifyAPIError("forbidden", status_code=403))
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US", None))
            assert "Shipping rates are not available for this shop" in result

    @pytest.mark.asyncio
    async def test_ships_to_province_false(self):
        """Country ships but the specific province is not in any zone's provinces[] list.

        Customer asks for a province that IS recognized (alias hit → code) but
        the zone only lists a different province → shipsToProvince=False.
        """
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        zones = [
            {
                "id": 1, "name": "Z1",
                "countries": [{"code": "US", "name": "United States", "provinces": [
                    {"code": "CA", "name": "California"}]}],
                "price_based_shipping_rates": [],
                "weight_based_shipping_rates": [],
                "carrier_shipping_rate_providers": [],
            },
        ]
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=zones)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            # "Texas" resolves via alias table → "TX", but Z1 only lists CA →
            # province not covered → shipsToProvince=False
            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US", "Texas"))
            assert "We don't ship to Texas, US" in result

    @pytest.mark.asyncio
    async def test_free_shipping_detected(self):
        """price_based rate with price=0 should be labeled Free shipping."""
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        zones = [{
            "id": 1, "name": "Z1",
            "countries": [{"code": "US", "provinces": []}],
            "price_based_shipping_rates": [
                {"name": "Standard", "price": "5.00", "min_subtotal": None, "max_subtotal": "50.00"},
                {"name": "Free", "price": "0.00", "min_subtotal": "50.00", "max_subtotal": None},
            ],
            "weight_based_shipping_rates": [],
            "carrier_shipping_rate_providers": [],
        }]
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=zones)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US", None))
            assert "Free shipping" in result
            assert "order subtotal $50.00 USD or above" in result

    @pytest.mark.asyncio
    async def test_carrier_no_price(self):
        """carrier_shipping_rate_providers should output 'rate calculated at checkout'."""
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        zones = [{
            "id": 1, "name": "Z1",
            "countries": [{"code": "US", "provinces": []}],
            "price_based_shipping_rates": [],
            "weight_based_shipping_rates": [],
            "carrier_shipping_rate_providers": [
                {"name": "UPS"},
                {"name": ""},
            ],
        }]
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=zones)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US", None))
            assert "UPS — rate calculated at checkout" in result
            assert "Carrier-calculated rate — calculated at checkout" in result

    @pytest.mark.asyncio
    async def test_weight_unit_lb(self):
        """weight_unit should come from shop.weightUnit, not hardcoded 'kg'."""
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "lb"}
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=COCO_ZONES)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("CN", None))
            assert "weight 0-5 lb" in result

    @pytest.mark.asyncio
    async def test_shop_tax_inclusion_failure_keeps_shipping_zones(self):
        """shipping_zones succeeds but shop_tax_inclusion fails → still
        return shipping rates, using default currency/weight_unit.

        Previously both calls were bundled in _gather_with_error, so a
        shop_tax_inclusion 5xx/timeout discarded the already-fetched zones
        and returned "Unable to query shipping info at this time." — wrong,
        because the rates were available.
        """
        from src.external.shopify_client import ShopifyAPIError

        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=COCO_ZONES)
            client.get_shop_tax_inclusion = AsyncMock(
                side_effect=ShopifyAPIError("shop graphql down", status_code=500)
            )
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("CN", None))
            # Rates must still be returned (default currency USD / weight_unit kg)
            assert "Shipping to CN" in result
            assert "Standard: $0.73 USD" in result
            assert "weight 0-5 kg" in result
            # Must NOT return the "unable to query" fallback
            assert "Unable to query shipping info" not in result


class TestDeliveryProfileBinding:
    def test_prefers_selected_zone_id_over_country_match(self):
        delivery_profile = {
            "zones": [
                {"id": "gid://shopify/DeliveryZone/1", "name": "Wrong", "country_codes": ["US"], "methods": []},
                {"id": "gid://shopify/DeliveryZone/2", "name": "Right", "country_codes": ["US"], "methods": []},
            ]
        }
        selected_zone = {
            "admin_graphql_api_id": "gid://shopify/DeliveryZone/2",
            "name": "Right",
        }

        matched = _find_dp_zone_for_selected_zone(delivery_profile, selected_zone, "US")
        assert matched is not None
        assert matched["id"] == "gid://shopify/DeliveryZone/2"

    @pytest.mark.asyncio
    async def test_uses_selected_zone_profile_instead_of_first_country_profile(self):
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        zones = [
            {
                "id": 1,
                "name": "US-East",
                "profile_id": "gid://shopify/DeliveryProfile/1",
                "admin_graphql_api_id": "gid://shopify/DeliveryZone/101",
                "countries": [{"code": "US", "provinces": []}],
                "price_based_shipping_rates": [],
                "weight_based_shipping_rates": [],
                "carrier_shipping_rate_providers": [],
            },
            {
                "id": 2,
                "name": "US-West",
                "profile_id": "gid://shopify/DeliveryProfile/2",
                "admin_graphql_api_id": "gid://shopify/DeliveryZone/202",
                "countries": [{"code": "US", "provinces": []}],
                "price_based_shipping_rates": [],
                "weight_based_shipping_rates": [],
                "carrier_shipping_rate_providers": [],
            },
        ]

        profile_1 = {
            "id": "gid://shopify/DeliveryProfile/1",
            "name": "Profile 1",
            "zones": [
                {
                    "id": "gid://shopify/DeliveryZone/101",
                    "name": "US-East",
                    "country_codes": ["US"],
                    "methods": [{
                        "name": "East Rate", "active": True, "is_carrier": False,
                        "price": "5.00", "currency": "USD", "conditions": [],
                    }],
                }
            ],
        }
        profile_2 = {
            "id": "gid://shopify/DeliveryProfile/2",
            "name": "Profile 2",
            "zones": [
                {
                    "id": "gid://shopify/DeliveryZone/202",
                    "name": "US-West",
                    "country_codes": ["US"],
                    "methods": [{
                        "name": "West Rate", "active": True, "is_carrier": False,
                        "price": "9.00", "currency": "USD", "conditions": [],
                    }],
                }
            ],
        }

        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get, \
                patch("src.tools.shipping_rules._select_zone", return_value=([zones[1]], ["US-West"])):
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=zones)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            client.get_delivery_profile = AsyncMock(side_effect=[profile_1, profile_2])
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US", None))
            assert "West Rate: $9.00 USD" in result
            assert "East Rate: $5.00 USD" not in result

    @pytest.mark.asyncio
    async def test_two_zones_sharing_one_profile_id_route_to_their_own_dp_zone(self):
        """your-shop shape: Domestic + International REST zones share the
        same profile_id, but each maps to its own deliveryProfile zone by
        admin_graphql_api_id. Each country must see only its own zone's rates.
        """
        shop_info = {"currency_code": "SGD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        zones = [
            {
                "id": 426221895871,
                "name": "Domestic",
                "profile_id": "gid://shopify/DeliveryProfile/95754977471",
                "admin_graphql_api_id": "gid://shopify/DeliveryZone/426221895871",
                "countries": [{"code": "SG", "provinces": []}],
                "price_based_shipping_rates": [],
                "weight_based_shipping_rates": [],
                "carrier_shipping_rate_providers": [],
            },
            {
                "id": 426221928639,
                "name": "International",
                "profile_id": "gid://shopify/DeliveryProfile/95754977471",
                "admin_graphql_api_id": "gid://shopify/DeliveryZone/426221928639",
                "countries": [{"code": "US", "provinces": []}],
                "price_based_shipping_rates": [],
                "weight_based_shipping_rates": [],
                "carrier_shipping_rate_providers": [],
            },
        ]
        delivery_profile = {
            "id": "gid://shopify/DeliveryProfile/95754977471",
            "name": "General profile",
            "zones": [
                {
                    "id": "gid://shopify/DeliveryZone/426221895871",
                    "name": "Domestic",
                    "country_codes": ["SG"],
                    "methods": [{
                        "name": "Standard", "active": True, "is_carrier": False,
                        "price": "5.0", "currency": "SGD", "conditions": [],
                    }],
                },
                {
                    "id": "gid://shopify/DeliveryZone/426221928639",
                    "name": "International",
                    "country_codes": ["US"],
                    "methods": [{
                        "name": "Expedited", "active": True, "is_carrier": False,
                        "price": "20.0", "currency": "SGD", "conditions": [],
                    }],
                },
            ],
        }
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=zones)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            # profile_ids dedupe to one — fetch is called once.
            client.get_delivery_profile = AsyncMock(return_value=delivery_profile)
            mock_get.return_value = client

            result_sg = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("SG", None))
            assert "Standard: SGD 5.00" in result_sg
            assert "Expedited" not in result_sg

            result_us = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US", None))
            assert "Expedited: SGD 20.00" in result_us
            assert "Standard" not in result_us

    @pytest.mark.asyncio
    async def test_delivery_profile_fetch_failure_surfaces_permission_hint(self):
        """When delivery_profile fetch raises (e.g. 403 on read_shipping missing)
        and REST zones have no rates, user should see a permission hint rather
        than the generic 'shown at checkout' message."""
        from src.external.shopify_client import ShopifyAPIError

        shop_info = {"currency_code": "SGD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        zones = [{
            "id": 1, "name": "Domestic",
            "profile_id": "gid://shopify/DeliveryProfile/1",
            "admin_graphql_api_id": "gid://shopify/DeliveryZone/1",
            "countries": [{"code": "SG", "provinces": []}],
            "price_based_shipping_rates": [],
            "weight_based_shipping_rates": [],
            "carrier_shipping_rate_providers": [],
        }]
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=zones)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            client.get_delivery_profile = AsyncMock(
                side_effect=ShopifyAPIError("forbidden", status_code=403)
            )
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("SG", None))
            assert "couldn't be loaded" in result
            assert "read_shipping" in result
            assert "shown at checkout" not in result

    @pytest.mark.asyncio
    async def test_rate_currency_mismatch_noted_in_header(self):
        """When delivery profile rates use a currency different from shop's
        default, the header should call out both rather than mislead."""
        shop_info = {"currency_code": "USD", "taxes_included": False, "tax_shipping": False, "weight_unit": "kg"}
        zones = [{
            "id": 1, "name": "Z1",
            "profile_id": "gid://shopify/DeliveryProfile/1",
            "admin_graphql_api_id": "gid://shopify/DeliveryZone/1",
            "countries": [{"code": "US", "provinces": []}],
            "price_based_shipping_rates": [],
            "weight_based_shipping_rates": [],
            "carrier_shipping_rate_providers": [],
        }]
        delivery_profile = {
            "id": "gid://shopify/DeliveryProfile/1",
            "name": "P1",
            "zones": [{
                "id": "gid://shopify/DeliveryZone/1",
                "name": "Z1",
                "country_codes": ["US"],
                "methods": [{
                    "name": "Standard", "active": True, "is_carrier": False,
                    "price": "5.0", "currency": "SGD", "conditions": [],
                }],
            }],
        }
        with patch("src.tools.shipping_rules.get_shopify_client_async") as mock_get:
            client = AsyncMock()
            client.get_shipping_zones = AsyncMock(return_value=zones)
            client.get_shop_tax_inclusion = AsyncMock(return_value=shop_info)
            client.get_delivery_profile = AsyncMock(return_value=delivery_profile)
            mock_get.return_value = client

            result = await get_shipping_rules.on_invoke_tool(_wrap(_ctx()), _invoke("US", None))
            assert "default currency: USD" in result
            assert "rates in SGD" in result

    def test_greater_than_zero_preserved_as_meaningful_condition(self):
        """`TOTAL_PRICE > 0` excludes free orders — must not be dropped like `>= 0`."""
        from src.tools.shipping_rules import _fmt_dp_price_condition
        conditions = [{
            "field": "TOTAL_PRICE",
            "operator": "GREATER_THAN",
            "amount": "0.0",
            "currency": "USD",
        }]
        out = _fmt_dp_price_condition(conditions, "USD")
        assert "above $0.00 USD" in out

    def test_greater_than_or_equal_zero_dropped_as_unconditional_floor(self):
        """`TOTAL_PRICE >= 0` is the implicit floor every method has — drop it."""
        from src.tools.shipping_rules import _fmt_dp_price_condition
        conditions = [{
            "field": "TOTAL_PRICE",
            "operator": "GREATER_THAN_OR_EQUAL_TO",
            "amount": "0.0",
            "currency": "USD",
        }]
        assert _fmt_dp_price_condition(conditions, "USD") == ""

    def test_less_than_or_equal_uses_or_below_not_under(self):
        """`<= X` should render as 'X or below', not 'under X' (which means < X)."""
        from src.tools.shipping_rules import _fmt_dp_price_condition
        conditions = [{
            "field": "TOTAL_PRICE",
            "operator": "LESS_THAN_OR_EQUAL_TO",
            "amount": "100.0",
            "currency": "USD",
        }]
        out = _fmt_dp_price_condition(conditions, "USD")
        assert "or below" in out
        assert "under" not in out
