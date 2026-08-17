"""return_tool tool — initiate a return/refund via Shopify API.

This is a sensitive action tool (HITL) — requires explicit user confirmation.
"""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async

logger = logging.getLogger(__name__)


@function_tool(needs_approval=True)
async def return_tool(
    context: RunContextWrapper[AgentContext],
    order_id: str,
    line_item_id: str,
    quantity: int = 1,
    restock_type: str = "return",
    reason: str = "",
) -> str:
    """Initiate a return/refund for a specific item.

    IMPORTANT: Only use this after confirming with the user. This creates
    an actual refund in Shopify.

    Args:
        order_id: Shopify order ID.
        line_item_id: The line item ID to refund.
        quantity: Quantity to return (default 1).
        restock_type: "return" (restock inventory), "no_restock", or "cancel".
        reason: Reason for the return (for internal notes).
    """
    client = await get_shopify_client_async(context.context.shop_name)

    refund_line_items = [{
        "line_item_id": int(line_item_id.rsplit("/", 1)[-1]) if "/" in line_item_id else int(line_item_id),
        "quantity": quantity,
        "restock_type": restock_type,
    }]

    try:
        result = await client.create_refund(
            order_id=order_id,
            refund_line_items=refund_line_items,
            shipping={"full_refund": False},
            note=reason or "Customer-initiated return via chatbot",
        )
        refund = result.get("refund", {})
        refund_id = refund.get("id", "N/A")
        processed = refund.get("processed_at", "pending")

        return (
            f"Return processed successfully.\n"
            f"Refund ID: {refund_id}\n"
            f"Status: {processed}\n"
            f"Items returned: {quantity}\n"
            f"Refund will be issued to the original payment method within 5-10 business days."
        )
    except Exception as e:
        logger.error(f"[return_tool] Shopify refund error: {e}")
        return f"Failed to process return. Error: {str(e)[:200]}"
