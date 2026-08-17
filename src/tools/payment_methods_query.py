"""payment_methods_query tool — query the shop's supported payment methods.

POSTs {shop_name} to ${CHATBOT_BACKEND_BASE_URL}/api/internal/payment/methods
and returns the supported digital wallets plus payment gateways (inferred from
historical orders) to the LLM. Response envelope: {code, msg, data}.
"""
import logging

import httpx

from agents import RunContextWrapper, function_tool
from src import config
from src.agent_core.context import AgentContext

logger = logging.getLogger(__name__)


@function_tool
async def payment_methods_query(context: RunContextWrapper[AgentContext]) -> str:
    """Query the payment methods the store supports at checkout.

    Use this when the user asks about payment options, e.g. "what payment
    methods do you accept?", "can I pay with Apple Pay / Google Pay /
    Shop Pay?", "which payment gateways does the store use?". Also use
    proactively in the PURCHASE stage if the user is about to check out
    and has not yet asked.

    Returns the supported digital wallets (e.g. SHOPIFY_PAY, APPLE_PAY,
    GOOGLE_PAY) and the payment gateways inferred from past orders.
    """
    base_url = config.CHATBOT_BACKEND_BASE_URL
    shop_name = context.context.shop_name or ""

    if not base_url:
        logger.error("[payment_methods_query] CHATBOT_BACKEND_BASE_URL not configured")
        return "I'm sorry, I can't look up payment methods right now. Please try again later."

    url = f"{base_url.rstrip('/')}/api/internal/payment/methods"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json={"shop_name": shop_name})
            if resp.status_code != 200:
                logger.warning(
                    "[payment_methods_query] backend returned %d: %s",
                    resp.status_code, resp.text[:300],
                )
                return "I'm sorry, I can't look up payment methods right now. Please try again later."
            data = resp.json()
    except Exception as e:
        logger.error("[payment_methods_query] backend call failed: %s", e)
        return "I'm sorry, I can't look up payment methods right now. Please try again later."

    if data.get("code") != 0:
        logger.warning(
            "[payment_methods_query] backend business error: code=%s msg=%s",
            data.get("code"), data.get("msg"),
        )
        return "I'm sorry, I can't look up payment methods right now. Please try again later."

    payload = data.get("data") or {}
    wallets = payload.get("supportedDigitalWallets") or []
    gateways = payload.get("paymentGateways") or []

    if not wallets and not gateways:
        return "No payment method information is currently available for this store."

    parts = []
    if wallets:
        parts.append("Supported digital wallets: " + ", ".join(wallets))
    if gateways:
        parts.append("Payment gateways (from past orders): " + ", ".join(gateways))
    return ". ".join(parts) + "."
