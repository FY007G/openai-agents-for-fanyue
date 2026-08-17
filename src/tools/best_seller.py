"""best_seller tool — returns top-selling products based on real GMV data.

Mirrors the Go implementation: queries Shopify GraphQL for the last 30 days
of orders, calculates GMV per product, and returns the top products sorted
by sales. Falls back to recently created products if order data is sparse.

Returns structured JSON stored in SDK session history; the streaming layer
extracts product cards by matching GIDs from LLM replies against tool_results.
"""
import json
import logging

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext
from src.api.perf import mark, t
from src.clients import get_shopify_client_async

logger = logging.getLogger(__name__)


def _product_to_dict(p: dict) -> dict:
    """Convert a Shopify product dict to a structured dict for JSON return."""
    variants = []
    for v in p.get("variants", []):
        price = v.get("price")
        compare_at = v.get("compareAtPrice") or 0
        try:
            compare_at_f = float(compare_at)
            price_f = float(price) if price is not None else 0
        except (TypeError, ValueError):
            compare_at_f, price_f = 0, 0
        on_sale = compare_at_f > 0 and compare_at_f > price_f
        variants.append({
            "variant_id": v.get("variant_id") or v.get("id"),
            "title": v.get("title"),
            "price": price,
            "compareAtPrice": compare_at,
            "on_sale": on_sale,
            "sku": v.get("sku"),
            "inventoryQuantity": v.get("inventoryQuantity", 0),
            "in_stock": v.get("in_stock", False),
        })

    return {
        "product_id": p.get("product_id", ""),
        "title": p.get("title", ""),
        "currency": p.get("currency", "USD"),
        "image_url": p.get("image_url"),
        "vendor": p.get("vendor"),
        "handle": p.get("handle"),
        "product_type": p.get("product_type"),
        "description": p.get("description"),
        "variants": variants,
    }


def _is_in_stock(p: dict) -> bool:
    """A product is in stock if at least one variant has inventory."""
    return any(v.get("in_stock", False) for v in p.get("variants", []))


@function_tool
async def best_seller(
    context: RunContextWrapper[AgentContext],
    limit: int = 5,
) -> str:
    """Get the best-selling products in the store.

    Uses real sales data (GMV from the last 30 days) to rank products.
    Falls back to recently created products if sales data is sparse.

    Args:
        limit: Number of products to return (default 5).
    """
    client = await get_shopify_client_async(context.context.shop_name)

    _pt = t()
    try:
        # 1. Get top-selling product IDs by GMV (over-fetch to allow for
        #    out-of-stock filtering below)
        product_ids = await client.get_top_selling_product_ids(limit=limit * 3)
    except Exception as e:
        logger.error(f"[best_seller] Failed to get top selling IDs: {e}")
        return json.dumps({"found": False, "products": []})
    _pt = mark("best_seller.get_top_selling_ids", _pt, count=len(product_ids or []))

    if not product_ids:
        return json.dumps({"found": False, "products": []})

    # 2. Fetch full product details
    try:
        products = await client.get_products_by_ids(product_ids)
    except Exception as e:
        logger.error(f"[best_seller] Failed to get product details: {e}")
        return json.dumps({"found": False, "products": []})
    _pt = mark("best_seller.get_products_by_ids", _pt, count=len(products or []))

    if not products:
        return json.dumps({"found": False, "products": []})

    # 3. Drop out-of-stock products (no variant has inventory)
    products = [p for p in products if _is_in_stock(p)]

    # 4. Trim to requested limit
    products = products[:limit]

    if not products:
        return json.dumps({"found": False, "products": []})

    # 5. Return structured JSON — stored in SDK session as tool_result,
    # used by streaming layer to build product cards
    return json.dumps({
        "found": True,
        "total_count": len(products),
        "products": [_product_to_dict(p) for p in products],
    }, ensure_ascii=False)
