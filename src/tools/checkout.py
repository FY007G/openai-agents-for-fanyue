"""checkout tool — local tool that records checkout intent.

Pure signal tool: stores intent data on AgentContext.ui_checkout, which the SSE
layer emits as a checkout event. The frontend renders a checkout button and
executes the actual Shopify checkout flow independently.

Deliberately does NOT read the Redis cart snapshot to gate the call. The Redis
snapshot is a lagging mirror synced by the frontend after `/cart/add.js`
succeeds; the frontend's real Shopify cart is the source of truth. Checking
Redis would reject legitimate checkouts when the sync hasn't landed yet (race
condition observed in past-tense add-to-cart flow). If the agent incorrectly
calls checkout on an empty cart, the user simply sees an empty Shopify checkout
page — recoverable, and preferable to blocking a valid checkout.
"""
import logging

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext

logger = logging.getLogger(__name__)


@function_tool(needs_approval=False)
async def checkout(
    context: RunContextWrapper[AgentContext],
    discount_code: str | None = None,
) -> str:
    """Proceed to checkout. Call this when the user is ready to check out.

    Emits a checkout event to the frontend, which renders a checkout button.
    The frontend's Shopify cart is the source of truth — this tool does not
    validate cart contents.

    Args:
        discount_code: Optional discount/promo code to apply at checkout.
    """
    ctx = context.context

    ctx.ui_checkout = {
        "discount_code": discount_code,
    }

    logger.info(
        "[checkout] Intent recorded: discount_code=%s",
        discount_code,
    )
    return "Checkout intent recorded. The frontend will render a checkout button for the customer to complete the order."
