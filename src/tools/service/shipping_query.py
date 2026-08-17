"""shipping_query tool — query fulfillment/tracking info.

Supports two modes:
  Mode A (order-based): Provide order_id + email → Shopify verification → fulfillment details
  Mode B (tracking-number-based): Provide tracking_number → 17track API → full tracking timeline
"""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async, get_tracking_client

logger = logging.getLogger(__name__)


@function_tool
async def shipping_query(
    context: RunContextWrapper[AgentContext],
    order_id: str | None = None,
    email: str | None = None,
    tracking_number: str | None = None,
) -> str:
    """Query shipping and tracking info for an order or tracking number.

    Two query modes:
    1. Order-based: provide order_id and email for privacy-protected Shopify lookup.
       Both order_id and email are required to protect other customers' privacy.
    2. Tracking number: provide a tracking_number for direct carrier tracking via 17track.
       No email needed — the tracking number itself is the lookup key.

    Args:
        order_id: Shopify order ID (requires email for verification).
        email: Customer email for identity verification (required with order_id).
        tracking_number: Carrier tracking number for direct lookup via 17track.
    """
    # ── Mode B: direct tracking number lookup ─────────────────────────────
    if tracking_number:
        return await _query_by_tracking_number(tracking_number)

    # ── Mode A: order-based Shopify lookup ────────────────────────────────
    oid = order_id or context.context.order_id
    if oid:
        return await _query_by_order(context, oid, email)

    # ── No sufficient info ────────────────────────────────────────────────
    return (
        "Please provide either:\n"
        "1. Your order ID and email address to look up shipping details, or\n"
        "2. A tracking number for direct carrier tracking."
    )


async def _query_by_tracking_number(tracking_number: str) -> str:
    """Mode B: query 17track API directly by tracking number."""
    client = get_tracking_client()
    if not client.api_key:
        return "Tracking service is not configured. Please contact support."

    try:
        result = await client.track(tracking_number)
        return _format_tracking_result(result)
    except Exception as e:
        logger.error(f"[shipping_query] 17track API error: {e}")
        return f"Unable to query tracking info at this time. Error: {str(e)[:200]}"


async def _query_by_order(
    context: RunContextWrapper[AgentContext],
    order_id: str,
    email: str | None,
) -> str:
    """Mode A: verify identity via email, then query Shopify fulfillments."""
    if not email:
        return "Please provide your email address to verify your identity before I can look up shipping details."

    shop_name = context.context.shop_name
    logger.info(
        f"[shipping_query] Mode A: shop_name={shop_name!r} order_id={order_id!r} email={email!r}"
    )

    try:
        client = await get_shopify_client_async(shop_name)

        # Step 1: Verify identity — list orders by email, find matching order_id
        result = await client.list_orders(email=email, limit=50)
        orders = result.get("orders", [])

        if not orders:
            return f"No orders found for email: {email}"

        # Normalize order_id for matching
        normalized = order_id if order_id.startswith("#") else f"#{order_id}"
        matched = [
            o for o in orders
            if o.get("name") == normalized or o.get("name") == order_id
            or str(o.get("id")) == order_id
        ]

        if not matched:
            return f"No order found with ID {order_id} for email: {email}."

        # Step 2: Get fulfillments for the verified order
        verified_order = matched[0]
        numeric_id = str(verified_order.get("id", order_id))
        fulfillment_result = await client.get_fulfillments(numeric_id)
        fulfillments = fulfillment_result.get("fulfillments", [])

        if not fulfillments:
            return "No shipping information found for this order. It may not have been shipped yet."

        return _format_fulfillments(fulfillments)

    except Exception as e:
        logger.error(f"[shipping_query] Shopify API error: {e}")
        return f"Unable to query shipping info at this time. Error: {str(e)[:200]}"


def _format_fulfillments(fulfillments: list[dict]) -> str:
    """Format Shopify fulfillment data into a readable string."""
    parts = []
    for f in fulfillments:
        status = f.get("status", "unknown")
        created = f.get("created_at", "N/A")
        updated = f.get("updated_at", "N/A")

        tracking_info = []
        for t in f.get("tracking_numbers", []):
            urls = f.get("tracking_urls", [])
            url_idx = f.get("tracking_numbers", []).index(t) if t in f.get("tracking_numbers", []) else -1
            url = urls[url_idx] if url_idx >= 0 and url_idx < len(urls) else None
            entry = f"  Tracking #: {t}"
            if url:
                entry += f" | URL: {url}"
            tracking_info.append(entry)

        carrier = f.get("tracking_company", "Unknown carrier")
        line_items = f.get("line_items", [])
        item_names = [li.get("title", "Unknown") for li in line_items[:5]]

        part = (
            f"Status: {status}\n"
            f"Carrier: {carrier}\n"
            f"Shipped: {created}\n"
            f"Updated: {updated}"
        )
        if tracking_info:
            part += "\n" + "\n".join(tracking_info)
        if item_names:
            part += f"\nItems: {', '.join(item_names)}"
        parts.append(part)

    return f"Shipping details for order:\n\n" + "\n---\n".join(parts)


def _format_tracking_result(result: dict) -> str:
    """Format 17track API result into a readable string."""
    lines = [
        f"Tracking #: {result.get('tracking_number', 'N/A')}",
        f"Carrier: {result.get('carrier', 'Unknown')}",
        f"Status: {result.get('status', 'Unknown')}",
    ]

    events = result.get("events", [])
    if events:
        lines.append("")
        lines.append("Tracking Timeline:")
        for ev in events:
            time_str = ev.get("time", "")
            location = ev.get("location", "")
            description = ev.get("description", "")
            location_part = f" [{location}]" if location else ""
            lines.append(f"  {time_str}{location_part} — {description}")

    if not events:
        lines.append("")
        lines.append("No tracking events available yet.")

    return "\n".join(lines)
