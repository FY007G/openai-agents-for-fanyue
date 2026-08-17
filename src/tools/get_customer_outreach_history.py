"""get_customer_outreach_history — SalesAgent tool to read outreach actions.

Enables SalesAgent to know what emails/messages have already been sent
to a customer, so it can reference them in conversation. Reads from the
gateway (the authoritative action store) via HTTP.
"""
import json
import logging

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext
from src.external.gateway_client import get_action_history as gateway_get_action_history

logger = logging.getLogger(__name__)


@function_tool
async def get_customer_outreach_history(
    ctx: RunContextWrapper[AgentContext],
    customer_id: str | None = None,
    days: int = 7,
) -> str:
    """Read recent outreach actions (emails, site messages) sent to this customer.

    Use this when the customer mentions receiving an email or message from the store.
    Returns the list of actions sent in the last N days.
    """
    cid = customer_id or ctx.context.customer_id or ctx.context.customer_email
    if not cid:
        logger.warning("[get_customer_outreach_history] No customer_id available")
        return json.dumps({"note": "No customer ID available"})

    logger.info("[get_customer_outreach_history] customer=%s days=%d", cid, days)

    try:
        history = await gateway_get_action_history(
            customer_id=ctx.context.customer_id,
            customer_email=ctx.context.customer_email,
            shop_name=ctx.context.shop_name,
            days=days,
        )
        # Filter to only sent/approved actions (not pending or rejected)
        active = [a for a in history if a.get("status") in ("approved", "sent")]
        logger.info(
            "[get_customer_outreach_history] Found %d active actions for customer=%s",
            len(active), cid,
        )
        return json.dumps(active, ensure_ascii=False)
    except Exception as e:
        logger.error("[get_customer_outreach_history] Error: %s", e)
        return json.dumps({"error": str(e)})
