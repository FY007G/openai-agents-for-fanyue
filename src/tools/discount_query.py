"""discount_query tool — query available discounts and promotions.

Wraps ShopifyClient.get_discounts() which is already fully implemented
(Shopify GraphQL, automatic + code discounts).
"""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src.clients import get_shop_settings_client, get_shopify_client_async

logger = logging.getLogger(__name__)


@function_tool
async def discount_query(
    context: RunContextWrapper[AgentContext],
    product_id: str | None = None,
    discount_type: str | None = None,
) -> str:
    """Query available discounts and promotions.

    Use this when the user asks about discounts, coupons, promotions,
    or sales. Also use proactively during RECOMMEND stage to check
    for applicable discounts on products being discussed.

    Args:
        product_id: Optional product ID to filter discounts applicable to this product.
        discount_type: Filter by "code" (promo codes) or "automatic" (auto-applied) or None for all.
    """
    shop_name = context.context.shop_name
    client = await get_shopify_client_async(shop_name)

    try:
        discounts = await client.get_discounts()
    except Exception as e:
        logger.error(f"[discount_query] Shopify API error: {e}")
        return f"Unable to query discounts at this time. Error: {str(e)[:200]}"

    if not discounts:
        return "No discounts or promotions are currently available."

    # Only keep active discounts (Shopify status is uppercase, e.g. ACTIVE)
    discounts = [d for d in discounts if (d.get("status", "").upper() == "ACTIVE")]
    if not discounts:
        return "No active discounts or promotions are currently available."

    # Apply merchant coupon exposure whitelist (mirrors Go ProductDiscount handler).
    # type != 0 → 优惠码(codes 非空)按白名单过滤；自动折扣(codes 为空)不过滤。
    # type == 0 → 不过滤，全部暴露。
    allowed_ids = await _load_allowed_coupon_ids(shop_name)
    if allowed_ids is not None:
        discounts = [
            d for d in discounts
            if not d.get("codes") or d.get("id") in allowed_ids
        ]
        if not discounts:
            return "No matching discounts found."

    # Filter by discount type
    if discount_type == "code":
        discounts = [d for d in discounts if d.get("codes")]
    elif discount_type == "automatic":
        discounts = [d for d in discounts if not d.get("codes")]

    # Filter by product applicability
    if product_id:
        applicable = []
        for d in discounts:
            if d.get("applies_to") == "all":
                applicable.append(d)
            elif product_id in d.get("product_ids", []):
                applicable.append(d)
            # Note: we can't check collection_ids without knowing the product's collections,
            # so we include collection-scoped discounts and note they may require the product
            # to be in the specified collection
            elif d.get("collection_ids"):
                applicable.append(d)
        discounts = applicable

    if not discounts:
        if product_id:
            return f"No specific discounts found for this product. Check the store for general promotions."
        return "No matching discounts found."

    # Store structured discount data on context for SSE discount_card event
    context.context.ui_discounts = [
        {
            "title": d.get("title", ""),
            "summary": d.get("summary", ""),
            "discount_type": d.get("discount_type", ""),
            "discount_value": d.get("discount_value", ""),
            "applies_to": d.get("applies_to", ""),
            "codes": d.get("codes", []),
            "ends_at": d.get("ends_at"),
            "buy_quantity": d.get("buy_quantity"),
        }
        for d in discounts
    ]

    # Format text for LLM
    parts = []
    for d in discounts:
        lines = [f"**{d.get('title', 'Discount')}**"]
        if d.get("summary"):
            lines.append(f"  Summary: {d['summary']}")
        lines.append(f"  Type: {d.get('discount_type', '?')} — {d.get('discount_value', '?')}")
        if d.get("buy_quantity"):
            lines.append(f"  Buy quantity: {d['buy_quantity']}")
        lines.append(f"  Applies to: {d.get('applies_to', '?')}")
        codes = d.get("codes", [])
        if codes:
            lines.append(f"  Promo codes: {', '.join(codes)}")
        if d.get("ends_at"):
            lines.append(f"  Expires: {d['ends_at']}")
        parts.append("\n".join(lines))

    return f"Found {len(discounts)} discount(s):\n\n" + "\n---\n".join(parts)


async def _load_allowed_coupon_ids(shop_name: str) -> set[str] | None:
    """Return whitelist of allowed discount IDs, or None if no whitelist (type==0).

    Mirrors Go ProductDiscount: type != 0 → 优惠码按白名单过滤，自动折扣不受限。
    Returns None when whitelist disabled, empty set when enabled but empty.
    """
    try:
        settings = await get_shop_settings_client().get_settings(shop_name)
    except Exception as e:
        logger.warning("[discount_query] load shop settings failed: %s", e)
        return None

    coupon_sync = settings.coupon_sync
    if not coupon_sync or coupon_sync.get("type", 0) == 0:
        return None

    coupons = coupon_sync.get("coupons") or []
    return {c.get("id") for c in coupons if c.get("id")}
