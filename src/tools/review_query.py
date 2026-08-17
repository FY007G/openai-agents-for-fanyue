"""review_query tool — query product reviews and ratings via Shopify Product Reviews API."""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async

logger = logging.getLogger(__name__)


@function_tool
async def review_query(
    context: RunContextWrapper[AgentContext],
    product_id: str | None = None,
) -> str:
    """Query product reviews and ratings.

    Use this when the user asks about reviews, ratings, or customer
    feedback for a specific product.

    Args:
        product_id: Product ID to query reviews for.
    """
    if not product_id:
        # Try current product from context
        product_id = context.context.current_product_id
        if not product_id:
            return "Please specify a product to look up reviews for."

    client = await get_shopify_client_async(context.context.shop_name)

    try:
        result = await client.get_product_reviews(product_id=product_id)
    except Exception as e:
        logger.error(f"[review_query] Shopify API error: {e}")
        return f"Unable to query reviews at this time. Error: {str(e)[:200]}"

    reviews = result.get("reviews", [])

    if not reviews:
        return "No reviews found for this product."

    # Store structured review data on context for SSE review_card event
    context.context.ui_reviews = [
        {
            "product_id": product_id,
            "rating": r.get("rating"),
            "author": r.get("author", "Anonymous"),
            "title": r.get("title", ""),
            "body": r.get("body", ""),
            "date": r.get("created_at", ""),
        }
        for r in reviews
    ]

    # Format text summary for the LLM
    parts = []
    for r in reviews:
        rating = r.get("rating", "?")
        author = r.get("author", "Anonymous")
        title = r.get("title", "")
        body = r.get("body", "")
        date = r.get("created_at", "")
        stars = "★" * int(rating) if isinstance(rating, (int, float)) else "?"
        entry = f"**{stars} {rating}/5** by {author} ({date})"
        if title:
            entry += f"\n  Title: {title}"
        if body:
            entry += f"\n  {body}"
        parts.append(entry)

    avg_rating = _compute_average(reviews)
    summary = f"Found {len(reviews)} review(s). Average rating: {avg_rating}/5\n\n"
    summary += "\n---\n".join(parts)

    return summary


def _compute_average(reviews: list[dict]) -> str:
    """Compute average rating from reviews."""
    ratings = [r.get("rating", 0) for r in reviews if r.get("rating")]
    if not ratings:
        return "N/A"
    return f"{sum(ratings) / len(ratings):.1f}"
