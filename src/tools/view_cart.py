"""view_cart tool — read the customer's current cart snapshot from Redis.

Reads the newest snapshot from the Redis list at
``customer:cart:<shop_name>:<session_id>`` (LPUSH semantics — index 0 is
newest) and returns it as JSON. Mirrors the parsing in
``src/api/app.py:_load_cart_snapshot`` but is self-contained to avoid a
``tools → api`` import coupling.
"""
import json
import logging

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext
from src.external import redis_client

logger = logging.getLogger(__name__)

_CART_KEY_FMT = "customer:cart:{shop}:{session}"


async def do_view_cart(ctx: AgentContext) -> str:
    """Core logic for view_cart — separated for testability.

    Public so other tools (e.g. checkout) can reuse the same Redis read
    instead of duplicating the cart-snapshot parsing.
    """
    shop = ctx.shop_name
    session = ctx.session_id
    if not shop or not session:
        logger.warning("[view_cart] missing shop_name or session_id")
        return json.dumps({"error": "Missing shop or session context"})

    key = _CART_KEY_FMT.format(shop=shop, session=session)
    try:
        elements = await redis_client.lrange(key, 0, 0)
    except Exception as e:
        logger.warning("[view_cart] lrange failed shop=%s session=%s err=%s", shop, session, e)
        return json.dumps({"error": str(e)})

    if not elements:
        return json.dumps({"empty": True})

    try:
        data = json.loads(elements[0])
        cart = data.get("snapshot", {}).get("cart")
        if not isinstance(cart, dict):
            return json.dumps({"empty": True})
        return json.dumps({"cart": cart, "empty": not cart.get("items")}, ensure_ascii=False)
    except Exception as e:
        logger.warning("[view_cart] decode failed shop=%s session=%s err=%s", shop, session, e)
        return json.dumps({"error": str(e)})


@function_tool(needs_approval=False)
async def view_cart(context: RunContextWrapper[AgentContext]) -> str:
    """Read the customer's current shopping cart contents.

    Use whenever the customer asks what's in their cart, wants to review it
    before checkout, or asks about cart totals/items. Always call this tool
    for the authoritative snapshot — do not guess from memory.

    Returns JSON:
      - {"cart": {item_count, total_price, currency, items[]}, "empty": false}
        when the cart has items
      - {"empty": true} when the cart is empty or no snapshot exists
      - {"error": "..."} on missing context or Redis/decode failure
    """
    return await do_view_cart(context.context)
