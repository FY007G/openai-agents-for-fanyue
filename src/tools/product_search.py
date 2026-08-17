"""product_search tool — wraps ProductSearchClient (ES) or ShopifyClient (GraphQL).

Returns structured JSON for both LLM reasoning and frontend card rendering.
The JSON is stored in SDK session history; the streaming layer extracts
product cards by matching GIDs from LLM replies against tool_results.

Backend is selected via config.PRODUCT_SEARCH_BACKEND:
  "elasticsearch" (default) — uses ProductSearchClient
  "shopify"              — uses ShopifyClient.search_products()
"""
import json
import logging

from agents import RunContextWrapper, function_tool
from src import config
from src.agent_core.context import AgentContext
from src.clients import get_product_search_client, get_shopify_client_async

logger = logging.getLogger(__name__)


def _product_to_dict(p: dict) -> dict:
    """Convert a raw product dict to a structured dict for JSON return."""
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
        "variant_colors": p.get("variant_colors", []),
        "variant_sizes": p.get("variant_sizes", []),
    }


async def _search_via_elasticsearch(
    shop_name: str,
    query: str | None,
    sku: str | None,
    color: str | None,
    size: str | None,
    price_min: float | None,
    price_max: float | None,
    sort_by: str | None,
    limit: int,
    on_sale: bool | None,
) -> dict:
    """Search products using Elasticsearch (ProductSearchClient)."""
    client = get_product_search_client()
    return await client.search(
        shop_name=shop_name,
        query=query,
        sku=sku,
        color=color,
        size=size,
        price_min=price_min,
        price_max=price_max,
        sort_by=sort_by,
        limit=limit,
        user_query=query,
        on_sale=on_sale,
    )


async def _search_via_shopify(
    shop_name: str,
    query: str | None,
    color: str | None,
    size: str | None,
    price_min: float | None,
    price_max: float | None,
    sort_by: str | None,
    limit: int,
) -> dict:
    """Search products using Shopify Admin API GraphQL."""
    client = await get_shopify_client_async(shop_name)
    return await client.search_products(
        query=query,
        color=color,
        size=size,
        price_min=price_min,
        price_max=price_max,
        sort_by=sort_by,
        limit=limit,
    )


def normalize_sku(value: str | None) -> str | None:
    """Normalize an explicit SKU value from the model/user."""
    if value is None:
        return None
    normalized = value.strip().strip(":#").strip()
    return normalized or None


def resolve_query_and_sku(query: str | None, sku: str | None) -> tuple[str | None, str | None]:
    """Resolve the effective free-text query and SKU for search backends."""
    normalized_query = query.strip() if isinstance(query, str) and query.strip() else None
    effective_sku = normalize_sku(sku)
    return normalized_query, effective_sku


@function_tool
async def product_search(
    context: RunContextWrapper[AgentContext],
    query: str | None = None,
    sku: str | None = None,
    color: str | None = None,
    size: str | None = None,
    price_min: float | None = None,
    price_max: float | None = None,
    sort_by: str | None = None,
    limit: int = 5,
    on_sale: bool | None = None,
) -> str:
    """Search products in the Shopify store.

    Use this when the user is looking for a product, browsing, or has specific
    criteria like color, size, or price range.

    Args:
        query: Free-text search query in the store's product catalog language.
            If the customer writes in a different language, translate their
            intent into the catalog language first.
        sku: Explicit SKU / Artikelnummer / item code when the customer is
            searching by product number. Prefer this over embedding the SKU in
            the free-text query.
        color: Color filter.
        size: Size filter.
        price_min: Minimum price filter.
        price_max: Maximum price filter.
        sort_by: Sort order — "price_asc", "price_desc", or None for relevance.
        limit: Max number of results (default 5).
        on_sale: When True, only return products that have at least one variant
            with compareAtPrice > 0 (i.e. on sale / markdown). Use this when the
            customer asks about discounts, sales, or 优惠. Note: this filters on
            the presence of a compare-at price; the actual "on sale" condition
            (compareAtPrice > price) is reflected per-variant in the result.
    """
    shop_name = context.context.shop_name or ""
    if not shop_name:
        logger.error("[product_search] shop_name is empty — context not injected")
        return json.dumps({"found": False, "error": "shop_name is required", "total_count": 0, "products": []})
    query, effective_sku = resolve_query_and_sku(query, sku)

    if config.PRODUCT_SEARCH_BACKEND == "shopify":
        if on_sale:
            logger.warning("on_sale filter is not supported by the shopify backend; ignoring")
        result = await _search_via_shopify(
            shop_name, query or effective_sku, color, size, price_min, price_max, sort_by, limit,
        )
    else:
        result = await _search_via_elasticsearch(
            shop_name, query, effective_sku, color, size, price_min, price_max, sort_by, limit, on_sale,
        )

    if not result.get("found"):
        return json.dumps({
            "found": False,
            "total_count": 0,
            "products": [],
            "message": result.get("message") or "",
            "suggestion": (
                "The store does not currently carry this product. Recommended next steps: "
                "(1) broaden the query to its category noun and search once more; "
                "(2) if the broadened search is still empty, call best_seller to surface popular alternatives; "
                "(3) if the customer insists on the exact product after steps 1-2, call transfer_to_human."
            ),
        }, ensure_ascii=False)

    products = result.get("products", [])

    return json.dumps({
        "found": True,
        "total_count": len(products),
        "products": [_product_to_dict(p) for p in products],
    }, ensure_ascii=False)
