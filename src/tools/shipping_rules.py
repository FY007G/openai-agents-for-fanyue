"""get_shipping_rules tool — look up shipping cost / free-shipping threshold
for a destination.

Primary source: Shopify GraphQL `deliveryProfile` (new Shipping Profiles UI).
Fallback: REST `shipping_zones.json` (legacy UI). The new UI stores rates
in deliveryProfile; REST shipping_zones returns empty rate arrays for shops
using it. We fetch both in parallel and prefer deliveryProfile rates when
available.

Returns shipping RULES, not a final quote — carrier-calculated rates
(UPS/FedEx) have no price until checkout, and this tool does not return
amounts for those. See docs/shipping-tax-agent-integration.md for the
full design.
"""
from __future__ import annotations

import asyncio
import logging
from decimal import Decimal, InvalidOperation

from babel.numbers import get_currency_symbol

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async
from src.external.shopify_client import ShopifyAPIError
from src.tools._province_matcher import resolve_province_code

logger = logging.getLogger(__name__)

_PROVINCE_LIST_LIMIT = 15


def _normalize_country_code(raw: str | None) -> str | None:
    """Normalize and validate ISO alpha-2 country code.

    Returns the uppercased 2-letter code, or None if invalid. Caller returns
    a fallback prompt asking the LLM to re-ask the customer.
    """
    if not raw:
        return None
    cleaned = raw.strip().upper()
    if len(cleaned) != 2 or not cleaned.isalpha():
        return None
    return cleaned


def _parse_decimal(value) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _fmt_amount(value: Decimal | None, currency: str) -> str:
    """Format a Decimal amount with currency symbol + code (e.g. '$0.73 USD').

    Uses en_US locale for the symbol so USD renders as '$' rather than the
    default-locale 'US$'. For currencies without an en_US symbol (e.g. SGD),
    babel returns the code itself — in that case we render as 'SGD 5.00'
    without a redundant trailing code.
    """
    if value is None:
        return "?"
    try:
        symbol = get_currency_symbol(currency, locale="en_US") or currency
    except Exception:
        symbol = currency
    if symbol == currency:
        return f"{currency} {value:.2f}"
    return f"{symbol}{value:.2f} {currency}"


def _fmt_price_condition(rate: dict, currency: str) -> str:
    """Format min_subtotal/max_subtotal boundary as a human-readable condition."""
    min_sub = _parse_decimal(rate.get("min_subtotal"))
    max_sub = _parse_decimal(rate.get("max_subtotal"))
    if min_sub is None and max_sub is None:
        return ""
    if min_sub is None:
        return f"order subtotal under {_fmt_amount(max_sub, currency)}"
    if max_sub is None:
        return f"order subtotal {_fmt_amount(min_sub, currency)} or above"
    return f"order subtotal {_fmt_amount(min_sub, currency)}-{_fmt_amount(max_sub, currency)}"


def _fmt_weight_condition(rate: dict, weight_unit: str) -> str:
    """Format weight_low/weight_high boundary with shop's weight unit."""
    low = rate.get("weight_low")
    high = rate.get("weight_high")
    # weight values may be int/float — format without trailing zeros
    def _w(v) -> str | None:
        if v is None:
            return None
        try:
            f = float(v)
            if f == int(f):
                return str(int(f))
            return f"{f:.4f}".rstrip("0").rstrip(".")
        except (TypeError, ValueError):
            return None
    low_s, high_s = _w(low), _w(high)
    unit = (weight_unit or "kg").lower()
    if low_s is None and high_s is None:
        return ""
    if low_s is None:
        return f"weight under {high_s} {unit}"
    if high_s is None:
        return f"weight {low_s} {unit} or above"
    return f"weight {low_s}-{high_s} {unit}"


def _collect_country_provinces(zones: list[dict], country_code: str) -> list[dict]:
    """Merge provinces[] from every zone that lists this country.

    Returns a deduped list (keyed by code). Selected before picking a single
    zone because province resolution must happen before zone priority logic.
    """
    seen: dict[str, dict] = {}
    for z in zones:
        for c in z.get("countries", []):
            if (c.get("code") or "").upper() != country_code:
                continue
            for p in c.get("provinces", []) or []:
                code = p.get("code")
                if code and code not in seen:
                    seen[code] = p
    return list(seen.values())


def _select_zone(
    zones: list[dict],
    country_code: str,
    province_code: str | None,
) -> tuple[list[dict], list[str]]:
    """Pick the matching zone(s) for a country/province.

    Returns (selected_zones, zone_names). zone_names lists ONLY the names of
    the selected zones (not every zone that contains the country). Multiple
    zones can be returned at the same priority (rare case where two zones
    both list the same country at the same level); caller merges their rates.

    Priority:
      a. province_code resolved AND a zone's country lists that province →
         province-level match.
      b. zone's country has empty provinces[] (country-wide coverage).
      c. province given & resolved but no zone lists it AND no country-level
         zone → shipsToProvince=False (empty list returned, names kept).
      d. no province given AND no country-level zone exists → use any zone
         containing the country. In practice Shopify lists ALL provinces of
         a country when listing any (fixture: CN=31, US=62, JP=47), so a
         zone with non-empty provinces[] still covers the whole country.
         The rare corner case of a merchant listing only a subset (e.g.
         US=[CA]) would over-claim coverage here — accepted tradeoff to
         avoid asking for a province on every country-only query.
      e. no zone contains the country at all → shipsToCountry=False
         (empty list, empty names).

    Note: "country appears only in zones whose provinces[] exclude the
    customer's province" (neither a, b, nor e) is handled by the tail
    `return [], _names(any_with_country)` — that's shipsToProvince=False.
    """
    province_level: list[dict] = []
    country_level: list[dict] = []
    any_with_country: list[dict] = []

    for z in zones:
        country_match = None
        for c in z.get("countries", []):
            if (c.get("code") or "").upper() == country_code:
                country_match = c
                break
        if not country_match:
            continue
        any_with_country.append(z)
        provs = country_match.get("provinces") or []
        if province_code and any((p.get("code") or "").upper() == province_code.upper() for p in provs):
            province_level.append(z)
        elif not provs:
            country_level.append(z)
        # else: zone lists the country but only with provinces != customer's.
        # Falls through to the tail return (shipsToProvince=False) when no
        # higher-priority zone matches.

    def _names(group: list[dict]) -> list[str]:
        return [z.get("name") for z in group if z.get("name")]

    if province_level:
        return province_level, _names(province_level)
    if country_level:
        return country_level, _names(country_level)
    # No province-level and no country-level match.
    if not province_code:
        # Customer didn't specify a province; fall back to any zone containing
        # the country (see note in docstring on the subset-provinces corner case).
        return any_with_country, _names(any_with_country)
    # Customer specified a province that no zone lists → shipsToProvince=False
    return [], _names(any_with_country)


def _format_rates(
    zone: dict,
    currency: str,
    weight_unit: str,
) -> list[str]:
    """Format the three rate arrays into display lines."""
    lines: list[str] = []

    for rate in zone.get("price_based_shipping_rates", []) or []:
        name = rate.get("name") or "Standard"
        price = _parse_decimal(rate.get("price"))
        if price is None:
            continue
        condition = _fmt_price_condition(rate, currency)
        if price == Decimal("0"):
            prefix = "Free shipping"
        else:
            prefix = f"{name}: {_fmt_amount(price, currency)}"
        line = f"- {prefix}"
        if condition:
            line += f" (condition: {condition})"
        lines.append(line)

    for rate in zone.get("weight_based_shipping_rates", []) or []:
        name = rate.get("name") or "Standard"
        price = _parse_decimal(rate.get("price"))
        if price is None:
            continue
        condition = _fmt_weight_condition(rate, weight_unit)
        if price == Decimal("0"):
            prefix = "Free shipping"
        else:
            prefix = f"{name}: {_fmt_amount(price, currency)}"
        line = f"- {prefix}"
        if condition:
            line += f" (condition: {condition})"
        lines.append(line)

    for rate in zone.get("carrier_shipping_rate_providers", []) or []:
        name = rate.get("name")
        if not name:
            line = "- Carrier-calculated rate — calculated at checkout"
        else:
            line = f"- {name} — rate calculated at checkout"
        lines.append(line)

    return lines


@function_tool
async def get_shipping_rules(
    context: RunContextWrapper[AgentContext],
    country_code: str,
    province: str | None = None,
) -> str:
    """Look up shipping options, costs, and free-shipping threshold for a destination.

    Use when the customer asks about shipping cost, delivery options, or whether
    the shop ships to their location. Returns shipping RULES, not a final quote —
    carrier-calculated rates (UPS, FedEx) have no price until checkout, and this
    tool does not return amounts for those.

    If the tool says the shop doesn't ship to a destination, the customer should
    still verify at checkout — some shops configure a "rest of world" zone that
    this tool doesn't detect.

    Args:
        country_code: ISO 3166-1 alpha-2 destination country code, e.g. 'US', 'JP'.
        province: Free-text province/state name as the customer said it, e.g.
            'California', 'Tokyo', '加州'. The tool resolves it to Shopify's
            internal province code automatically. Omit if the customer only
            mentioned a country.
    """
    raw_country = country_code
    country = _normalize_country_code(country_code)
    if not country:
        return (
            f"Country code '{raw_country}' is not a valid ISO alpha-2 code; "
            "please ask the customer for the 2-letter country code."
        )

    province_text = (province or "").strip() or None

    client = await get_shopify_client_async(context.context.shop_name)

    # Fetch shipping_zones (zone/country/province structure + profile_id),
    # shop tax inclusion (currency, weight_unit), in parallel. Delivery
    # profile fetch depends on profile_id from shipping_zones, so it runs
    # in a second step.
    zones_result, shop_result = await asyncio.gather(
        client.get_shipping_zones(),
        client.get_shop_tax_inclusion(),
        return_exceptions=True,
    )

    if isinstance(zones_result, BaseException):
        if isinstance(zones_result, ShopifyAPIError) and zones_result.status_code == 403:
            return "Shipping rates are not available for this shop."
        logger.warning("[get_shipping_rules] shipping_zones error: %s", zones_result)
        return "Unable to query shipping info at this time."

    zones: list[dict] = zones_result or []
    if isinstance(shop_result, BaseException):
        logger.info("[get_shipping_rules] shop_tax_inclusion failed, using defaults: %s", shop_result)
        shop_info: dict | None = None
    else:
        shop_info = shop_result

    if not zones:
        return f"We don't ship to {country}."

    currency = (shop_info or {}).get("currency_code") or "USD"
    weight_unit = (shop_info or {}).get("weight_unit") or "kg"

    # Fetch delivery profiles (new Shipping Profiles UI) for real rates.
    # REST shipping_zones may return empty rate arrays for shops using the
    # new UI — delivery profile is the authoritative source there.
    profile_ids = _extract_profile_ids(zones)
    delivery_profiles_by_id: dict[str, dict] = {}
    dp_fetch_failed: bool = False
    if profile_ids:
        dp_results = await asyncio.gather(
            *(client.get_delivery_profile(pid) for pid in profile_ids),
            return_exceptions=True,
        )
        for pid, r in zip(profile_ids, dp_results):
            if isinstance(r, dict):
                delivery_profiles_by_id[pid] = r
            elif isinstance(r, BaseException):
                # Likely 403 (read_shipping scope missing) or transport error.
                # Surface to user instead of silently degrading to "shown at checkout".
                logger.warning("[get_shipping_rules] delivery_profile fetch failed for %s: %s", pid, r)
                dp_fetch_failed = True
            else:
                # None — profile not found, or GraphQL returned errors swallowed
                # by _graphql_query (e.g. undefinedField on older API versions).
                logger.warning("[get_shipping_rules] delivery_profile returned no data for %s", pid)
                dp_fetch_failed = True

    # Province resolution before zone selection (priority logic needs province_code)
    province_code: str | None = None
    if province_text:
        merged_provinces = _collect_country_provinces(zones, country)
        province_code = resolve_province_code(country, province_text, merged_provinces)
        if not province_code:
            # Ambiguous / unrecognized — return list to ask customer
            return _unrecognized_province_message(country, province_text, merged_provinces)

    selected_zones, zone_names = _select_zone(zones, country, province_code)

    if not selected_zones:
        # No zone matched at the right level. Distinguish:
        # - country not in any zone → shipsToCountry=False
        # - country in some zone but customer gave a province not covered → shipsToProvince=False
        any_country_in_zone = any(
            any((c.get("code") or "").upper() == country for c in z.get("countries", []))
            for z in zones
        )
        if not any_country_in_zone:
            return f"We don't ship to {country}."
        # any_country_in_zone True + selected_zones empty → customer gave a
        # province that no zone lists. (The "no province given" case is
        # handled by _select_zone's any_with_country fallback above.)
        if province_text:
            return f"We don't ship to {province_text}, {country}."
        # Defensive: shouldn't reach here because _select_zone returns
        # any_with_country when province_code is None.
        return f"We don't ship to {country}."

    # Format rates: prefer delivery profile (new UI), fall back to REST rates.
    all_lines: list[str] = []
    rate_currencies: set[str] = set()
    for z in selected_zones:
        profile_id = z.get("profile_id")
        if not profile_id:
            continue
        dp = delivery_profiles_by_id.get(profile_id)
        if not dp:
            continue
        dp_zone = _find_dp_zone_for_selected_zone(dp, z, country)
        if dp_zone:
            lines, curs = _format_dp_methods(dp_zone, currency)
            all_lines.extend(lines)
            rate_currencies.update(curs)

    if not all_lines:
        # Fall back to REST shipping_zones rates (legacy UI shops)
        for z in selected_zones:
            all_lines.extend(_format_rates(z, currency, weight_unit))

    header_zone = ", ".join(f"zone: {n}" for n in zone_names) if zone_names else "zone: -"
    header_province = f", province: {province_code}" if province_code else ""
    # Header currency: shop default. If any rate uses a different currency,
    # call it out so the header doesn't contradict the rate lines.
    extra_currencies = sorted(c for c in rate_currencies if c != currency)
    if extra_currencies:
        header_currency = f", default currency: {currency}, rates in {', '.join(extra_currencies)}"
    else:
        header_currency = f", currency: {currency}"
    header = f"Shipping to {country} ({header_zone}{header_province}{header_currency})"

    if not all_lines:
        if dp_fetch_failed:
            return (
                f"{header}\n"
                "Shipping rates are configured for this destination but couldn't be loaded. "
                "This usually means the shop hasn't granted read_shipping permission; "
                "please ask the merchant to update the app's access scopes."
            )
        return f"{header}\nShipping is available to this destination; specific rates are shown at checkout."

    return header + "\n" + "\n".join(all_lines)


def _unrecognized_province_message(country: str, province_text: str, provinces: list[dict]) -> str:
    """Return a message listing known provinces when the customer's input is ambiguous."""
    if not provinces:
        return (
            f"Couldn't recognize '{province_text}' as a province of {country}, "
            f"and no province list is available. Please ask the customer for the "
            f"province name or code."
        )
    names = [p.get("name") or p.get("code") for p in provinces if p.get("name") or p.get("code")]
    total = len(names)
    shown = names[:_PROVINCE_LIST_LIMIT]
    suffix = f" (and {total - len(shown)} more)" if total > len(shown) else ""
    listing = ", ".join(shown)
    return (
        f"Couldn't recognize '{province_text}' as a province of {country}. "
        f"Please ask the customer to pick from: {listing}{suffix}."
    )


# ── Delivery profile (new Shipping Profiles UI) ──────────────────────────


def _extract_profile_ids(zones: list[dict]) -> list[str]:
    """Collect unique delivery profile GIDs from REST shipping_zones."""
    seen: list[str] = []
    for z in zones:
        pid = z.get("profile_id")
        if pid and pid not in seen:
            seen.append(pid)
    return seen


def _find_dp_zone(delivery_profile: dict, country_code: str) -> dict | None:
    """Find the delivery profile zone containing the destination country."""
    for z in delivery_profile.get("zones") or []:
        if country_code in (z.get("country_codes") or []):
            return z
    return None


def _find_dp_zone_for_selected_zone(delivery_profile: dict, selected_zone: dict, country_code: str) -> dict | None:
    """Find the delivery-profile zone corresponding to the selected REST zone.

    Prefer exact zone identity (admin_graphql_api_id/id), then fall back to
    zone name within the same profile, then country-only match as a last resort.
    """
    selected_zone_gid = selected_zone.get("admin_graphql_api_id")
    selected_zone_name = selected_zone.get("name")

    if selected_zone_gid:
        for z in delivery_profile.get("zones") or []:
            if z.get("id") == selected_zone_gid:
                return z

    if selected_zone_name:
        for z in delivery_profile.get("zones") or []:
            if z.get("name") == selected_zone_name and country_code in (z.get("country_codes") or []):
                return z

    return _find_dp_zone(delivery_profile, country_code)


def _fmt_dp_price_condition(conditions: list[dict], currency: str) -> str:
    """Format delivery profile method conditions into a human-readable string.

    Merges TOTAL_PRICE conditions into a min-max range. Skips the unconditional
    floor `>= 0` (every method has it implicitly), but preserves `> 0` which
    excludes free orders. Weight conditions are appended separately.
    """
    min_price: Decimal | None = None
    min_op: str | None = None  # "GT" | "GTE"
    max_price: Decimal | None = None
    max_op: str | None = None  # "LT" | "LTE"
    weight_parts: list[str] = []

    for c in conditions:
        field = (c.get("field") or "").upper()
        op = (c.get("operator") or "").upper()
        if field == "TOTAL_PRICE" and "amount" in c:
            amt = _parse_decimal(c.get("amount"))
            if amt is None:
                continue
            if op == "GREATER_THAN_OR_EQUAL_TO":
                # Skip unconditional floor (>= 0); every method has it.
                if amt > Decimal("0") and (min_price is None or amt > min_price):
                    min_price = amt
                    min_op = "GTE"
            elif op == "GREATER_THAN":
                # > 0 is meaningful (excludes free orders) — preserve.
                if min_price is None or amt > min_price:
                    min_price = amt
                    min_op = "GT"
            elif op == "LESS_THAN_OR_EQUAL_TO":
                if max_price is None or amt < max_price:
                    max_price = amt
                    max_op = "LTE"
            elif op == "LESS_THAN":
                if max_price is None or amt < max_price:
                    max_price = amt
                    max_op = "LT"
        elif field in ("WEIGHT", "TOTAL_WEIGHT") and "weight" in c:
            w = c.get("weight")
            unit = (c.get("unit") or "kg").lower()
            op_text = {
                "GREATER_THAN_OR_EQUAL_TO": "≥",
                "LESS_THAN_OR_EQUAL_TO": "≤",
                "GREATER_THAN": ">",
                "LESS_THAN": "<",
            }.get(op, op)
            weight_parts.append(f"weight {op_text} {w} {unit}")

    price_str = ""
    if min_price is not None and max_price is not None:
        price_str = f"order subtotal {_fmt_amount(min_price, currency)}-{_fmt_amount(max_price, currency)}"
    elif min_price is not None:
        if min_op == "GT":
            price_str = f"order subtotal above {_fmt_amount(min_price, currency)}"
        else:
            price_str = f"order subtotal {_fmt_amount(min_price, currency)} or above"
    elif max_price is not None:
        if max_op == "LT":
            price_str = f"order subtotal under {_fmt_amount(max_price, currency)}"
        else:
            price_str = f"order subtotal {_fmt_amount(max_price, currency)} or below"

    parts = [p for p in [price_str] + weight_parts if p]
    return ", ".join(parts)


def _format_dp_methods(zone: dict, currency: str) -> tuple[list[str], set[str]]:
    """Format delivery profile method definitions into display lines.

    Returns (lines, currencies_used) so the caller can flag rate currencies
    that differ from the shop's default currency in the header.
    """
    lines: list[str] = []
    currencies: set[str] = set()
    for m in zone.get("methods") or []:
        if not m.get("active"):
            continue
        if m.get("is_carrier"):
            name = m.get("name") or "Carrier-calculated rate"
            lines.append(f"- {name} — rate calculated at checkout")
            continue
        price = _parse_decimal(m.get("price"))
        if price is None:
            continue
        cur = m.get("currency") or currency
        currencies.add(cur)
        name = m.get("name") or "Standard"
        condition = _fmt_dp_price_condition(m.get("conditions") or [], cur)
        if price == Decimal("0"):
            prefix = "Free shipping"
        else:
            prefix = f"{name}: {_fmt_amount(price, cur)}"
        line = f"- {prefix}"
        if condition:
            line += f" (condition: {condition})"
        lines.append(line)
    return lines, currencies
