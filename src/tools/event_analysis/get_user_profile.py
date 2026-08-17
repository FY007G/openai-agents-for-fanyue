"""get_user_profile — read user profile from UserProfileStore.

Wraps the existing UserProfileStore.get_profile() for EventAnalysisAgent.
"""
import json
import logging

from agents import function_tool, RunContextWrapper

from src.agent_core.event_analysis_context import EventAnalysisContext

logger = logging.getLogger(__name__)


@function_tool
async def get_user_profile(
    ctx: RunContextWrapper[EventAnalysisContext],
    customer_id: str,
) -> str:
    """Read the customer's user profile (preferences, behavioral data, purchase history).

    Returns structured profile data for personalizing outreach content.
    """
    logger.info("[get_user_profile] Querying profile for customer=%s", customer_id)

    # If pre-loaded into context, return directly
    if ctx.context.user_profile:
        logger.info("[get_user_profile] Returning pre-loaded profile for customer=%s", customer_id)
        return json.dumps(ctx.context.user_profile, ensure_ascii=False)

    # Fallback: load from store
    try:
        from src.clients import get_user_profile_store
        store = get_user_profile_store()
        profile = await store.get_profile(customer_id)
        if profile:
            logger.info("[get_user_profile] Found profile for customer=%s", customer_id)
            return json.dumps(profile, ensure_ascii=False)
        else:
            logger.info("[get_user_profile] No profile found for customer=%s", customer_id)
            return json.dumps({"note": "No user profile found", "customer_id": customer_id})
    except Exception as e:
        logger.error("[get_user_profile] Error for customer=%s: %s", customer_id, e)
        return json.dumps({"error": str(e)})
