"""bundle_query tool — query product bundles and package deals.

Bundles in most Shopify stores are multi-product discounts.
This tool identifies discounts that apply to multiple products
and presents them as bundle deals.
"""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async
from src.tools.discount_query import _load_allowed_coupon_ids

logger = logging.getLogger(__name__)


@function_tool
async def bundle_query(
    context: RunContextWrapper[AgentContext],
    product_id: str | None = None,
    category: str | None = None,
) -> str:
    """Query product bundles and package deals.

    Use this when the user asks about bundles, package deals,
    or combined product offers.

    Args:
        product_id: Optional product ID to find bundles containing this product.
        category: Optional category to filter bundles (not yet supported, reserved).
    """
    shop_name = context.context.shop_name
    client = await get_shopify_client_async(shop_name)

    try:
        discounts = await client.get_discounts()
    except Exception as e:
        logger.error(f"[bundle_query] Shopify API error: {e}")
        return f"Unable to query bundles at this time. Error: {str(e)[:200]}"

    # Apply merchant coupon exposure whitelist (same semantics as discount_query).
    allowed_ids = await _load_allowed_coupon_ids(shop_name)
    if allowed_ids is not None:
        discounts = [
            d for d in discounts
            if not d.get("codes") or d.get("id") in allowed_ids
        ]

    # Filter for discounts that apply to specific products (not "all")
    # and involve multiple products or collections — these are the "bundles"
    bundles = []
    for d in discounts:
        applies_to = d.get("applies_to", "all")
        product_ids = d.get("product_ids", [])
        collection_ids = d.get("collection_ids", [])
        variant_ids = d.get("variant_ids", [])

        # A "bundle" is a discount that applies to specific items (not store-wide)
        # and involves multiple products or is scoped to a collection
        is_bundle = (
            (applies_to in ("products", "variants") and len(product_ids) + len(variant_ids) >= 1)
            or (applies_to == "collections" and collection_ids)
        )

        if not is_bundle:
            continue

        # If a specific product_id is requested, filter to bundles that include it
        if product_id:
            if product_id not in product_ids and product_id not in variant_ids:
                # Also include collection-scoped bundles (can't easily check membership)
                if not collection_ids:
                    continue

        bundles.append(d)

    if not bundles:
        if product_id:
            return "No bundle deals found for this product."
        return "No bundle deals are currently available."

    # Store structured bundle data on context for SSE bundle_card event
    context.context.ui_bundles = [
        {
            "title": b.get("title", ""),
            "summary": b.get("summary", ""),
            "discount_type": b.get("discount_type", ""),
            "discount_value": b.get("discount_value", ""),
            "applies_to": b.get("applies_to", ""),
            "product_ids": b.get("product_ids", []),
            "collection_ids": b.get("collection_ids", []),
            "codes": b.get("codes", []),
            "ends_at": b.get("ends_at"),
        }
        for b in bundles
    ]

    # Format text for LLM
    parts = []
    for b in bundles:
        lines = [f"**{b.get('title', 'Bundle Deal')}**"]
        if b.get("summary"):
            lines.append(f"  Summary: {b['summary']}")
        lines.append(f"  Discount: {b.get('discount_type', '?')} — {b.get('discount_value', '?')}")
        lines.append(f"  Applies to: {b.get('applies_to', '?')}")
        product_ids = b.get("product_ids", [])
        if product_ids:
            lines.append(f"  Products: {', '.join(product_ids[:5])}")
        collection_ids = b.get("collection_ids", [])
        if collection_ids:
            lines.append(f"  Collections: {', '.join(collection_ids[:5])}")
        codes = b.get("codes", [])
        if codes:
            lines.append(f"  Promo codes: {', '.join(codes)}")
        if b.get("ends_at"):
            lines.append(f"  Expires: {b['ends_at']}")
        parts.append("\n".join(lines))

    return f"Found {len(bundles)} bundle deal(s):\n\n" + "\n---\n".join(parts)
