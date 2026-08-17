"""get_tax_rules tool — whether displayed prices include tax, and whether
shipping is taxed. Sourced from Shopify Markets GraphQL (per-country) with
shop-level GraphQL fallback. See docs/shipping-tax-agent-integration.md.
"""
from __future__ import annotations

import asyncio
import logging

import aiohttp

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async
from src.external.shopify_client import ShopifyAPIError
from src.tools.shipping_rules import _normalize_country_code

logger = logging.getLogger(__name__)

# Transient transport-level errors that should silently fall back to shop-level.
# Programming errors (TypeError/KeyError/AttributeError) deliberately NOT caught
# here — let them surface so we notice the bug.
_TRANSIENT = (aiohttp.ClientError, asyncio.TimeoutError)


# Strategy enum values from Shopify InclusiveTaxPricingStrategy
_ADD_AT_CHECKOUT = "ADD_TAXES_AT_CHECKOUT"
_INCLUDES_IN_PRICE = "INCLUDES_TAXES_IN_PRICE"
_INCLUDES_BASED_ON_COUNTRY = "INCLUDES_TAXES_IN_PRICE_BASED_ON_COUNTRY"


@function_tool
async def get_tax_rules(
    context: RunContextWrapper[AgentContext],
    country_code: str | None = None,
) -> str:
    """Look up whether displayed prices include tax and whether shipping is taxed.

    Use when the customer asks about tax, VAT, or whether the price they see is
    final. Does NOT return a tax amount — Shopify calculates tax at checkout
    from the delivery address.

    Args:
        country_code: ISO 3166-1 alpha-2 country code of the customer. Improves
            accuracy for shops selling across multiple markets. Omit to use
            shop-level defaults.
    """
    raw_country = country_code
    country = _normalize_country_code(country_code)
    if country_code and not country:
        return (
            f"Country code '{raw_country}' is not a valid ISO alpha-2 code; "
            "please ask the customer for the 2-letter country code."
        )

    client = await get_shopify_client_async(context.context.shop_name)

    # Try markets (per-country precise) first
    try:
        markets = await client.get_markets_with_tax()
    except ShopifyAPIError as e:
        logger.info("[get_tax_rules] markets unavailable (status=%s): %s", e.status_code, e)
        markets = []
    except _TRANSIENT as e:
        logger.warning("[get_tax_rules] markets transient error: %s", e)
        markets = []

    if country and markets:
        for m in markets:
            pi = m.get("price_inclusions")
            if not pi:
                continue
            codes = m.get("country_codes") or []
            if country not in codes:
                continue
            strategy = pi.get("inclusive_tax_pricing_strategy")
            if not strategy:
                # priceInclusions object exists but strategy is null — schema
                # allows inclusive_duties_pricing_strategy without tax strategy.
                # The market path can't give a precise tax answer in this case,
                # so fall through to shop-level (which can also answer tax_shipping).
                continue
            market_name = m.get("name") or "market"
            return _format_market(strategy, market_name)

    # Fallback: shop-level GraphQL
    try:
        shop = await client.get_shop_tax_inclusion()
    except _TRANSIENT as e:
        logger.warning("[get_tax_rules] shop tax inclusion transient error: %s", e)
        return "Unable to query tax information at this time."
    except ShopifyAPIError as e:
        logger.warning("[get_tax_rules] shop tax inclusion API error (status=%s): %s", e.status_code, e)
        return "Unable to query tax information at this time."

    return _format_shop(shop)


def _format_market(strategy: str | None, market_name: str) -> str:
    """Format a market-resolved tax answer.

    Note: market schema does NOT expose `taxShipping`, so this path cannot
    answer whether shipping is taxed. The LLM is instructed to say so and
    suggest checking checkout if asked about shipping tax.
    """
    if strategy == _INCLUDES_IN_PRICE:
        body = (
            "Prices shown already include tax. No additional tax is added at checkout."
        )
    elif strategy == _INCLUDES_BASED_ON_COUNTRY:
        body = (
            "Prices for this market include tax based on destination country. "
            "Final tax treatment is confirmed at checkout."
        )
    elif strategy == _ADD_AT_CHECKOUT:
        body = (
            "Prices shown do not include tax. Tax is calculated at checkout "
            "based on the delivery address."
        )
    else:
        # Unknown / null strategy — fall back to shop-level wording but
        # keep the market attribution for transparency.
        body = (
            "Tax treatment for this market may vary by destination country. "
            "Final tax is calculated at checkout."
        )
    return f"{body}\n(resolved from market: {market_name})"


def _format_shop(shop: dict) -> str:
    """Format the shop-level fallback answer, including tax_shipping field."""
    taxes_included = bool(shop.get("taxes_included"))
    tax_shipping = bool(shop.get("tax_shipping"))

    if taxes_included:
        body = (
            "Prices shown typically include tax. Exact treatment may vary by "
            "destination country; final tax is confirmed at checkout."
        )
    else:
        body = (
            "Prices shown typically do not include tax, which is calculated at "
            "checkout based on the delivery address. Exact treatment may vary "
            "by destination country."
        )
    shipping_line = "Shipping is taxed." if tax_shipping else "Shipping is not taxed."
    return f"{body}\n{shipping_line}\n(resolved from shop)"
