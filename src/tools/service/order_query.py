"""order_query tool — query order status from Shopify (consumer-facing).

Requires both order_name and email for privacy protection:
queries by email first, then filters by order_name.
"""
import logging
import re

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async
from src.external.shopify_client import ShopifyAPIError

logger = logging.getLogger(__name__)


def _normalize_order_name(s: str) -> str:
    """Strip whitespace, leading '#', and uppercase — so '# Z J1149' matches '#ZJ1149'."""
    return re.sub(r"\s+", "", s).lstrip("#").upper()


@function_tool
async def order_query(
    context: RunContextWrapper[AgentContext],
    order_name: str | None = None,
    email: str | None = None,
) -> str:
    """Query order status from Shopify (consumer-facing, privacy-protected).

    Use this when a customer asks about their order status or order details.
    Both order_name and email are required to protect other customers' privacy.

    Args:
        order_name: Order number (e.g., "#1004" or "1004").
        email: Customer email for identity verification.
    """
    if not order_name or not email:
        missing = []
        if not order_name:
            missing.append("order number")
        if not email:
            missing.append("email address")
        return f"Please provide your {' and '.join(missing)} so I can look up your order."

    shop_name = context.context.shop_name
    logger.info(f"[order_query] shop_name={shop_name!r} order_name={order_name!r} email={email!r}")
    client = await get_shopify_client_async(shop_name)

    try:
        # Query by email first, then filter by order name
        result = await client.list_orders(email=email, limit=50)
        orders = result.get("orders", [])

        if not orders:
            return f"No orders found for email: {email}"

        # Match by normalized name (ignore whitespace, leading '#', case)
        # so user input "#ZJ1149" matches Shopify's "# Z J1149" format.
        target = _normalize_order_name(order_name)
        matched = [
            o for o in orders
            if _normalize_order_name(o.get("name", "")) == target
        ]

        if not matched:
            return f"No order found with number {order_name} for email: {email}."

        return _format_order(matched[0])
    except ShopifyAPIError as e:
        logger.error(f"[order_query] Shopify API error: status={e.status_code} {e}")
        if e.status_code == 403 and "protected customer data" in str(e).lower():
            return (
                "Order lookup is currently unavailable because the app hasn't been granted "
                "access to protected customer data. Please ask the store admin to request "
                "Protected Customer Data access in the Shopify Partner Dashboard "
                "(App setup → Protected customer data access). "
                "See https://shopify.dev/docs/apps/launch/protected-customer-data"
            )
        return f"Unable to query order at this time. Error: {str(e)[:200]}"
    except Exception as e:
        logger.error(f"[order_query] Unexpected error: {e}")
        return f"Unable to query order at this time. Error: {str(e)[:200]}"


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
