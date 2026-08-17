"""transfer_to_human tool — forwards human-handoff requests to the chatbot backend.

POSTs {shop_name, customer_id, reply_language, dict:{reason, urgency, summary}}
to ${CHATBOT_BACKEND_BASE_URL}/api/internal/human-handoff and returns the
backend's `text` reply to the LLM. No auth required.
"""
import logging

import httpx
from agents import RunContextWrapper, function_tool

from src import config
from src.agent_core.context import AgentContext

logger = logging.getLogger(__name__)


async def _do_transfer(
    ctx: AgentContext,
    reason: str,
    urgency: str = "normal",
    summary: str | None = None,
) -> str:
    """Core logic for transfer_to_human — separated for testability."""
    # SSE branch: emit human_handoff event for the frontend to collect email.
    # No external backend call; gateway persistence happens when the consumer
    # submits the email via POST /api/human-handoff.
    if config.HUMAN_HANDOFF_MODE == "sse":
        ctx.ui_human_handoff = {
            "summary": summary or "",
            "reason": reason,
            "urgency": urgency,
            "reply_language": ctx.reply_lang or "",
            "customer_id": ctx.customer_id,
        }
        logger.info(
            "[transfer_to_human] SSE branch: shop=%s session=%s urgency=%s",
            ctx.shop_name, ctx.session_id, urgency,
        )
        return (
            "A handoff card will appear for the customer to leave their email. "
            "In your reply, warmly let the customer know: "
            "(1) please click the handoff button below to open the handoff card; "
            "(2) fill in their email so the merchant's human agent can reply within 5 days. "
            "Always refer to the handoff button using the customer's own language "
            "(e.g. \"转人工\" in Chinese, \"Talk to human\" in English, "
            "\"人間の担当者に切り替える\" in Japanese) — match the customer's reply language. "
            "Keep it concise and do not repeat the conversation summary."
        )

    base_url = config.CHATBOT_BACKEND_BASE_URL
    customer_id = ctx.customer_id or ctx.customer_email or "unknown"
    shop_name = ctx.shop_name or ""

    if not base_url:
        logger.error("[transfer_to_human] CHATBOT_BACKEND_BASE_URL not configured — cannot transfer")
        return (
            "I'm sorry, I couldn't connect you to a human agent right now. "
            "Please try again later."
        )

    payload = {
        "shop_name": shop_name,
        "customer_id": customer_id,
        "reply_language": ctx.reply_lang or "",
        "dict": {
            "reason": reason,
            "urgency": urgency,
            "summary": summary,
        },
    }

    url = f"{base_url.rstrip('/')}/api/internal/human-handoff"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code != 200:
                logger.warning(
                    "[transfer_to_human] backend returned %d: %s",
                    resp.status_code, resp.text[:300],
                )
                return (
                    "I'm sorry, I couldn't connect you to a human agent right now. "
                    "Please try again later."
                )
            data = resp.json()
    except Exception as e:
        logger.error("[transfer_to_human] backend call failed: %s", e)
        return (
            "I'm sorry, I couldn't connect you to a human agent right now. "
            "Please try again later."
        )

    # Backend envelope: {"code":0, "msg":"", "data":{"text":..., "human_online":...}}
    code = data.get("code")
    if code != 0:
        logger.warning("[transfer_to_human] backend business error: code=%s msg=%s", code, data.get("msg"))
        return (
            "I'm sorry, I couldn't connect you to a human agent right now. "
            "Please try again later."
        )

    payload = data.get("data") or {}
    text = payload.get("text") or ""
    human_online = bool(payload.get("human_online"))
    logger.info(
        "[transfer_to_human] Handoff submitted: shop=%s customer=%s urgency=%s human_online=%s",
        shop_name, customer_id, urgency, human_online,
    )

    if not human_online:
        settings = ctx.shop_settings
        email = settings.email_address if settings else None
        if email:
            text = (
                text + " "
                "AI action: the human agent is currently offline. In your reply to the customer, "
                f"after delivering the message above, proactively invite the customer to email the "
                f"store at {email} so the merchant can follow up by email. Mention the email address "
                f"explicitly and match the customer's reply language. Do not invent any other contact channel."
            )
    return text


@function_tool
async def transfer_to_human(
    context: RunContextWrapper[AgentContext],
    reason: str,
    urgency: str = "normal",
    summary: str | None = None,
) -> str:
    """Request a transfer to a human customer service agent.

    Call this tool when ANY of the following is true — do NOT keep replying with
    text alone once a trigger is met:

    1. The customer explicitly asks for a human (e.g., "let me talk to a real
       person", "I want human support", "转人工", "snakk med et menneske").
    2. The situation requires human judgment the AI cannot provide (e.g., a
       complex return/refund dispute, a damaged-goods complaint, price
       negotiation, order-not-received claim, or product-mismatch complaint).
    3. The customer has repeated the SAME complaint or frustration across 2 or
       more turns without progress (e.g., re-stating the problem, saying "you
       keep saying the same thing", "no one is helping me", "same answer every
       time"). Repeating an apology + "please send an email" is NOT progress —
       escalate instead.
    4. The customer threatens public negative action (e.g., posting on social
       media/Facebook, writing a bad review, warning other buyers, "I'll put
       this on FB", "ikke kjøp derfra", "I'll warn people"). Treat this as an
       urgent escalation — do not respond with another generic apology.
    5. The customer reports that prior outreach (emails, messages, support
       tickets) has gone unanswered for days, especially when combined with
       frustration or threats above.
    6. The customer's message is primarily a complaint, accusation of dishonesty
       ("useriøs", "scam", "unreliable", "uerlig"), or a warning to others —
       even if they have NOT explicitly asked for a human.

    When in doubt between answering and transferring, prefer transferring —
    a human can always re-route, but a stuck AI loop damages trust.

    Args:
        reason: Why the customer wants a human (e.g., "complex return dispute",
            "complaint about damaged product", "wants to negotiate price",
            "customer reports unanswered emails and threatens to post on FB").
        urgency: How urgent the request is — "normal" or "urgent".
            Use "urgent" for angry/frustrated customers, threats of public
            negative action, safety/health complaints, or when the customer
            has asked for help multiple times. Default to "urgent" whenever
            trigger 3, 4, or 5 above applies.
        summary: Optional brief summary of the conversation so far, to help
            the human agent understand context quickly. Include the customer's
            core complaint, what has already been promised/tried, and any
            order number or email if known.
    """
    return await _do_transfer(context.context, reason, urgency, summary)
