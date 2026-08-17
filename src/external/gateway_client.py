"""HTTP client for agent → gateway calls.

Reuses the GATEWAY_URL + GATEWAY_AGENT_SHARED_SECRET pattern from
token_refresh.py. Used by agent-side tools that need to read state owned
by the gateway (e.g. action history for SalesAgent outreach awareness).
"""
import logging

import httpx

from src import config

logger = logging.getLogger(__name__)


async def get_action_history(
    customer_id: str | None = None,
    customer_email: str | None = None,
    shop_name: str | None = None,
    days: int = 7,
) -> list[dict]:
    """Fetch outreach action history from the gateway.

    Returns a list of action dicts (action_id, action_type, action_content,
    risk_level, status, ...). Returns [] on failure so callers degrade
    gracefully.
    """
    gateway_url = config.GATEWAY_URL
    shared_secret = config.GATEWAY_AGENT_SHARED_SECRET

    if not gateway_url or not shared_secret:
        logger.warning(
            "[gateway_client] GATEWAY_URL or GATEWAY_AGENT_SHARED_SECRET not configured — returning empty history",
        )
        return []

    params: dict[str, str | int] = {"days": days}
    if customer_id:
        params["customer_id"] = customer_id
    if customer_email:
        params["customer_email"] = customer_email
    if shop_name:
        params["shop_name"] = shop_name

    url = f"{gateway_url}/api/events/actions/history"
    headers = {"X-Shared-Secret": shared_secret}

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, params=params, headers=headers)
            if resp.status_code != 200:
                logger.warning(
                    "[gateway_client] action history returned %d: %s",
                    resp.status_code, resp.text[:300],
                )
                return []
            data = resp.json()
            return data.get("actions", [])
    except Exception as e:
        logger.error("[gateway_client] action history fetch failed: %s", e)
        return []
