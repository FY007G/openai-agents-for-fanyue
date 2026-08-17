"""return_query tool — query return/refund status from Shopify."""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async

logger = logging.getLogger(__name__)


@function_tool
async def return_query(
    context: RunContextWrapper[AgentContext],
    order_id: str | None = None,
) -> str:
    """Query return/refund status for an order.

    Use this when the user asks about the status of a return or refund,
    how much was refunded, or when they'll receive their refund.

    Args:
        order_id: Shopify order ID.
    """
    client = await get_shopify_client_async(context.context.shop_name)
    oid = order_id or context.context.order_id

    if not oid:
        return "Please provide an order ID so I can check the return/refund status."

    try:
        result = await client.get_refunds(oid)
        refunds = result.get("refunds", [])

        if not refunds:
            return "No returns or refunds found for this order."

        parts = []
        for r in refunds:
            created = r.get("created_at", "N/A")
            processed = r.get("processed_at", "N/A")
            note = r.get("note", "")

            refund_line_items = r.get("refund_line_items", [])
            items_str = []
            for rli in refund_line_items:
                li = rli.get("line_item", {})
                title = li.get("title", "Unknown")
                qty = rli.get("quantity", 0)
                subtotal = rli.get("subtotal", "?")
                restock = rli.get("restock_type", "no_restock")
                items_str.append(f"  - {title} x{qty} | Refund: {subtotal} | Restock: {restock}")

            part = f"Return processed: {processed or created}"
            if note:
                part += f"\nNote: {note}"
            if items_str:
                part += "\nItems:\n" + "\n".join(items_str)
            parts.append(part)

        return f"Return/refund status:\n\n" + "\n---\n".join(parts)
    except Exception as e:
        logger.error(f"[return_query] Shopify API error: {e}")
        return f"Unable to query return status at this time. Error: {str(e)[:200]}"
