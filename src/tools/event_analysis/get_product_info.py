"""get_product_info — query product details for personalizing outreach content.

Reuses existing ProductSearchClient or ShopifyClient.
"""
import json
import logging

from agents import function_tool, RunContextWrapper

from src.agent_core.event_analysis_context import EventAnalysisContext

logger = logging.getLogger(__name__)


@function_tool
async def get_product_info(
    ctx: RunContextWrapper[EventAnalysisContext],
    product_id: str,
) -> str:
    """Query product details (title, price, image, variants, stock) for personalizing outreach content.

    Use this to reference specific products in email/site_message content.
    """
    logger.info("[get_product_info] Querying product_id=%s", product_id)

    try:
        from src.clients import get_product_search_client
        client = get_product_search_client()
        results = await client.search(product_id, top_k=1)
        if results:
            product = results[0]
            logger.info("[get_product_info] Found product: id=%s title=%s", product_id, product.get("title", ""))
            return json.dumps(product, ensure_ascii=False, default=str)
        else:
            logger.info("[get_product_info] No search results for product_id=%s, trying Shopify", product_id)
    except Exception as e:
        logger.warning("[get_product_info] ProductSearchClient failed: %s, falling back to Shopify", e)

    # Fallback: try ShopifyClient
    try:
        from src.clients import get_shopify_client
        shopify = get_shopify_client(ctx.context.shop_name)
        product = await shopify.get_product(product_id)
        if product:
            logger.info("[get_product_info] Found via Shopify: id=%s", product_id)
            return json.dumps(product, ensure_ascii=False, default=str)
    except Exception as e:
        logger.warning("[get_product_info] Shopify fallback also failed: %s", e)

    logger.info("[get_product_info] Product not found: id=%s", product_id)
    return json.dumps({"error": f"Product not found: {product_id}"})
