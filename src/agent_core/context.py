"""AgentContext — shared context that flows through all agents in a conversation.

Maps directly to architecture design Section 2.5.
"""
from typing import Any

from pydantic import BaseModel, Field

from src.external.shop_settings import ShopSettings


class AgentContext(BaseModel):
    """Shared context across both agents in a conversation."""

    # Customer identity
    customer_id: str | None = None
    customer_email: str | None = None
    customer_name: str | None = None

    # Shopify store
    shop_name: str | None = None
    product_lang: str = "en"  # catalog language from shops.product_lang
    shop_settings: ShopSettings | None = None

    # Shopping session state (for SalesAgent)
    current_product_id: str | None = None
    current_variant_id: str | None = None
    collected_needs: dict[str, Any] = Field(default_factory=dict)
    conversation_stage: str = "greeting"  # greeting | need_discovery | search | recommend | compare | purchase
    saved_shopping_state: dict[str, Any] | None = None  # preserved across handoffs

    # Order context (for ServiceAgent — Phase 2)
    order_id: str | None = None
    tracking_number: str | None = None

    # User profile snapshot (loaded from DB at session start)
    user_profile: dict[str, Any] = Field(default_factory=dict)

    # Router metadata
    initial_intent: str | None = None  # set by intent router

    # Conversation metadata
    session_id: str | None = None
    language: str = "en"  # "en" or "zh" — from frontend, currently unused
    reply_lang: str | None = None  # computed reply language, None = LLM decides
    reply_lang_source: str | None = None  # how reply_lang was decided, for tracing

    # Last assistant text emitted in the previous turn. Used by the router LLM
    # classifier to disambiguate short follow-ups (e.g. "查到了么？" after a
    # discount-query offer). None on first turn or after an empty LLM response.
    last_assistant_message: str | None = None

    # Latest cart snapshot from Redis (customer:cart:<shop>:<session_id>) —
    # {item_count, total_price, currency, items}. None when no snapshot loaded.
    cart_snapshot: dict[str, Any] | None = None

    # One-shot flag: set by /chat endpoint when the user message is a past-tense
    # add-to-cart ("I've added X to my cart", "已加入购物车了", etc.). Consumed by
    # streaming.py to skip product_cards SSE emission (the agent's ack text
    # still contains the product GID per SalesAgent prompt, which would
    # otherwise be re-extracted into a redundant product card). Reset to False
    # after consumption and at the start of each turn.
    skip_product_cards: bool = False

    # UI payload: structured data for frontend rendering (not consumed by LLM)
    ui_discounts: list[dict[str, Any]] = Field(default_factory=list)
    ui_reviews: list[dict[str, Any]] = Field(default_factory=list)
    ui_bundles: list[dict[str, Any]] = Field(default_factory=list)
    ui_add_to_cart: list[dict[str, Any]] = Field(default_factory=list)
    ui_checkout: dict[str, Any] | None = None
    ui_human_handoff: dict[str, Any] | None = None
