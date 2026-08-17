"""update_user_profile tool — update the user's profile with learned preferences.

Used during NEED_DISCOVERY when the user reveals preferences (style, budget, color,
category), or when the user explicitly provides personal information.
"""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src.clients import get_user_profile_store

logger = logging.getLogger(__name__)


@function_tool
async def update_user_profile(
    context: RunContextWrapper[AgentContext],
    name: str | None = None,
    region: str | None = None,
    style: str | None = None,
    budget: str | None = None,
    preferred_colors: list[str] | None = None,
    preferred_categories: list[str] | None = None,
) -> str:
    """Update the user's profile with learned preferences.

    Use this during NEED_DISCOVERY when the user reveals preferences
    (style, budget, color, category), or when the user explicitly
    provides personal information.

    Args:
        name: User's name.
        region: User's region or country.
        style: Preferred style (casual, formal, sporty, etc.).
        budget: Budget range (budget, mid-range, premium).
        preferred_colors: List of preferred colors (e.g., ["black", "navy"]).
        preferred_categories: List of preferred product categories (e.g., ["jackets", "accessories"]).
    """
    # Build updates dict from non-None params
    updates: dict = {}

    if name:
        updates["name"] = name
    if region:
        updates["region"] = region

    preferences: dict = {}
    if style:
        preferences["style"] = style
    if budget:
        preferences["budget"] = budget
    if preferred_colors:
        preferences["colors"] = preferred_colors
    if preferred_categories:
        preferences["categories"] = preferred_categories

    if preferences:
        updates["preferences"] = preferences

    if not updates:
        return "No profile updates provided. Nothing to update."

    # Determine the key for persistence
    customer_id = context.context.customer_id
    if not customer_id and context.context.customer_email:
        customer_id = context.context.customer_email

    if customer_id:
        store = get_user_profile_store()
        merged = await store.update_profile(customer_id, updates)
        context.context.user_profile = merged
        logger.info(f"[update_user_profile] Persisted profile for {customer_id}: {list(updates.keys())}")
    else:
        # No persistent ID — update in-memory only
        context.context.user_profile = _deep_merge(context.context.user_profile, updates)
        logger.info("[update_user_profile] Updated in-memory profile (no customer_id)")

    updated_fields = ", ".join(updates.keys())
    return f"User profile updated: {updated_fields}. Profile will be used for personalized recommendations."


def _deep_merge(base: dict, updates: dict) -> dict:
    """Recursively merge updates into base dict."""
    result = base.copy()
    for key, value in updates.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
