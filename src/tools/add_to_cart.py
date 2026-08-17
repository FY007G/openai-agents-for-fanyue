"""add_to_cart tool — local tool that records add-to-cart intent.

No longer calls Shopify API. Stores intent data on AgentContext.ui_add_to_cart
(list), which the SSE layer emits as add_to_cart + product_cards events.
Frontend executes the actual Shopify Cart API and writes back via /chat/sync-cart.
"""
import logging

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext

logger = logging.getLogger(__name__)


@function_tool(needs_approval=False)
async def add_to_cart(
    context: RunContextWrapper[AgentContext],
    product_id: str,
    variant_id: str | None = None,
    quantity: int = 1,
) -> str:
    """Add a product variant to the shopping cart.

    IMPORTANT RULES:
    - product_id is REQUIRED. Always pass the product_id of the item
      the user wants to add.
    - variant_id: Pass the specific variant_id ONLY if the user has
      clearly specified which variant (size, color, etc.) they want.
      If the user has NOT specified a variant, pass null — the
      frontend will present a variant selector.
    - Always check the variant's in_stock status from search results
      before passing a variant_id.

    Args:
        product_id: Product ID to add to cart (Shopify GID format). REQUIRED.
        variant_id: Specific variant ID if the user has chosen one.
            Pass null if multiple variants exist and the user hasn't selected one.
        quantity: Quantity to add (default 1).
    """
    ctx = context.context

    # Idempotency: if the synced cart snapshot already contains this item, the
    # frontend has already executed the Shopify Cart API (e.g. the user clicked
    # the product card's Add to Cart button, which fired Shopify Cart API +
    # /chat/sync-cart). Skip re-emitting the add_to_cart SSE to avoid a
    # duplicate variant selector card on the customer's screen.
    #
    # IDs may be in either Shopify GID form (gid://shopify/Product/12345) or a
    # bare numeric string ("12345") — normalize by stripping the gid prefix
    # and comparing the trailing ID.
    def _norm(id_str: str | None) -> str:
        if not id_str:
            return ""
        return id_str.rsplit("/", 1)[-1]

    norm_pid = _norm(product_id)
    norm_vid = _norm(variant_id)
    items = ctx.cart_snapshot.get("items", []) if ctx.cart_snapshot else []
    for it in items:
        it_pid = _norm(it.get("product_id"))
        it_vid = _norm(it.get("variant_id"))
        if (norm_pid and it_pid == norm_pid) or (norm_vid and it_vid == norm_vid):
            logger.info(
                "[add_to_cart] Skipping duplicate: product_id=%s variant_id=%s already in cart snapshot",
                product_id, variant_id,
            )
            return (
                "Add-to-cart skipped: this item is already in the cart (frontend already "
                "executed the Shopify Cart API). Do NOT re-emit add_to_cart; proceed to "
                "checkout guidance instead."
            )

    intent = {
        "product_id": product_id,
        "selected_variant_id": variant_id,
        "quantity": quantity,
    }
    ctx.ui_add_to_cart.append(intent)

    logger.info(
        "[add_to_cart] Intent recorded: product_id=%s variant_id=%s quantity=%d",
        product_id, variant_id, quantity,
    )

    if variant_id:
        return "Add-to-cart intent recorded (single variant). The frontend will add the chosen variant to the cart."
    else:
        return "Add-to-cart intent recorded (multiple variants). The frontend will present a variant selector for the user to confirm."
