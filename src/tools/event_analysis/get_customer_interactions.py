"""get_customer_interactions — read structured interaction context from SalesAgent/ServiceAgent sessions.

Returns AgentContext fields (conversation_stage, collected_needs, current_product_id, etc.)
NOT raw chat history — only structured fields for zero-LLM-cost collaboration.
"""
import json
import logging

from agents import function_tool, RunContextWrapper

from src.agent_core.event_analysis_context import EventAnalysisContext

logger = logging.getLogger(__name__)


@function_tool
async def get_customer_interactions(
    ctx: RunContextWrapper[EventAnalysisContext],
    customer_id: str,
) -> str:
    """Read the customer's recent interaction context from SalesAgent/ServiceAgent sessions.

    Returns structured fields: conversation_stage, collected_needs, current_product_id, etc.
    Does NOT return raw chat history.
    """
    logger.info(
        "[get_customer_interactions] Querying for customer=%s",
        customer_id,
    )

    # If pre-loaded into context, return directly
    if ctx.context.customer_interactions:
        logger.info(
            "[get_customer_interactions] Returning pre-loaded context for customer=%s",
            customer_id,
        )
        return json.dumps(ctx.context.customer_interactions, ensure_ascii=False)

    # Fallback: try to load from Redis session store
    try:
        from src.external import redis_client as _redis
        from src import config

        # Scan for active sessions for this customer
        # Session keys follow pattern: salesagent:{shop_name}:session:{session_id}
        # We look up the most recent session by scanning the in-memory store
        # For MVP, return empty context if not pre-loaded
        logger.info(
            "[get_customer_interactions] No pre-loaded context for customer=%s, returning empty",
            customer_id,
        )
        return json.dumps({"note": "No active session context found", "customer_id": customer_id})

    except Exception as e:
        logger.error(
            "[get_customer_interactions] Error reading interactions for customer=%s: %s",
            customer_id, e,
        )
        return json.dumps({"error": str(e)})
