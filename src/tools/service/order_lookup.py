"""order_lookup tool — query all orders for a customer (merchant-facing).

No privacy restriction: given an email, returns all matching orders.
Intended for MerchantAgent (not mounted on ServiceAgent).
"""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async

logger = logging.getLogger(__name__)


@function_tool
async def order_lookup(
    context: RunContextWrapper[AgentContext],
    email: str,
    limit: int = 10,
) -> str:
    """Look up all orders for a customer by email (merchant-facing).

    Use this when a merchant needs to find all orders associated with a
    customer's email address. No order-name verification required.

    Args:
        email: Customer email to search.
        limit: Maximum number of orders to return (default 10).
    """
    client = await get_shopify_client_async(context.context.shop_name)

    try:
        result = await client.list_orders(email=email, limit=limit)
        orders = result.get("orders", [])

        if not orders:
            return f"No orders found for email: {email}"

        parts = [_format_order(o) for o in orders]
        return f"Found {len(orders)} order(s) for {email}:\n\n" + "\n---\n".join(parts)
    except Exception as e:
        logger.error(f"[order_lookup] Shopify API error: {e}")
        return f"Unable to query orders at this time. Error: {str(e)[:200]}"


def _format_order(order: dict) -> str:
    """Format an order dict into a readable string for the LLM."""
    name = order.get("name", order.get("order_number", "N/A"))
    status = order.get("financial_status", "unknown")
    fulfillment = order.get("fulfillment_status", "unfulfilled")
    total = order.get("total_price", "?")
    currency = order.get("currency", "USD")
    created = order.get("created_at", "N/A")
    email = order.get("email", "N/A")

    lines = [
        f"Order: {name}",
        f"Status: {status} | Fulfillment: {fulfillment or 'unfulfilled'}",
        f"Total: {currency} {total}",
        f"Date: {created}",
    ]

    if email:
        lines.append(f"Email: {email}")

    line_items = order.get("line_items", [])
    if line_items:
        items_str = []
        for item in line_items[:10]:
            title = item.get("title", "Unknown")
            qty = item.get("quantity", 0)
            price = item.get("price", "?")
            items_str.append(f"  - {title} x{qty} @ {currency} {price}")
        lines.append("Items:\n" + "\n".join(items_str))

    return "\n".join(lines)
