"""Chat service — message persistence and history queries."""
import json
import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.models.chat_message import ChatMessage
from src.gateway.models.conversation_ref import ConversationRef

logger = logging.getLogger(__name__)

# Event types that should be persisted
PERSIST_EVENTS = {
    "tool_call", "tool_result", "message", "product_cards",
    "handoff", "discount_card", "review_card", "bundle_card",
    "add_to_cart", "checkout", "human_handoff", "approval_required",
}


async def get_or_create_conversation_ref(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
) -> int:
    """Return the merchant-facing short code (conversation_ref.id) for a
    session, creating the registration on first sight."""
    ref, _ = await register_conversation(db, shop_name, session_id)
    return ref.id


async def register_conversation(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
    customer_id: str | None = None,
) -> tuple["ConversationRef", bool]:
    """Register a session and return (ref, created).

    The returned row's id is the merchant-facing short code. ``created`` is
    True only on the session's first sight, so callers can emit a compact
    "new session" notification instead of streaming the full conversation.
    """
    stmt = select(ConversationRef).where(
        ConversationRef.shop_name == shop_name,
        ConversationRef.session_id == session_id,
    )
    ref = (await db.execute(stmt)).scalars().first()
    if ref is not None:
        if customer_id and not ref.customer_id:
            ref.customer_id = customer_id
            await db.commit()
            await db.refresh(ref)
        return ref, False
    ref = ConversationRef(
        shop_name=shop_name,
        session_id=session_id,
        customer_id=customer_id,
    )
    db.add(ref)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception(
            "[ChatService] register_conversation failed: shop=%s session=%s",
            shop_name, session_id,
        )
        raise
    await db.refresh(ref)
    return ref, True


async def save_user_message(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
    content: str,
    customer_id: str | None = None,
) -> ChatMessage:
    msg = ChatMessage(
        shop_name=shop_name,
        session_id=session_id,
        role="user",
        content=content,
    )
    db.add(msg)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("[ChatService] save_user_message failed: shop=%s session=%s", shop_name, session_id)
        raise
    await register_conversation(db, shop_name, session_id, customer_id)
    return msg


async def save_event_message(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
    event_type: str,
    data: str,
) -> ChatMessage | None:
    if event_type not in PERSIST_EVENTS:
        return None

    agent_name = None
    tool_name = None

    try:
        data_obj = json.loads(data) if data else {}
    except (json.JSONDecodeError, TypeError):
        data_obj = {}

    if event_type == "message":
        agent_name = data_obj.get("agent")
    elif event_type == "tool_call":
        tool_name = data_obj.get("tool")

    msg = ChatMessage(
        shop_name=shop_name,
        session_id=session_id,
        role=event_type,
        content=data,
        agent_name=agent_name,
        tool_name=tool_name,
    )
    db.add(msg)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("[ChatService] save_event_message failed: shop=%s session=%s type=%s", shop_name, session_id, event_type)
        raise
    await get_or_create_conversation_ref(db, shop_name, session_id)
    return msg


async def get_chat_history(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
    limit: int = 200,
    offset: int = 0,
) -> list[ChatMessage]:
    # Fetch the latest `limit` messages (DESC), then reverse to ASC for display.
    stmt = (
        select(ChatMessage)
        .where(ChatMessage.shop_name == shop_name, ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    return list(reversed(result.scalars().all()))


async def get_chat_sessions(
    db: AsyncSession,
    shop_name: str,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """List distinct sessions with latest message time and count."""
    stmt = (
        select(
            ChatMessage.session_id,
            func.max(ChatMessage.created_at).label("last_message_at"),
            func.count(ChatMessage.id).label("message_count"),
        )
        .where(ChatMessage.shop_name == shop_name)
        .group_by(ChatMessage.session_id)
        .order_by(func.max(ChatMessage.created_at).desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    return [
        {
            "session_id": row.session_id,
            "shop_name": shop_name,
            "last_message_at": row.last_message_at,
            "message_count": row.message_count,
        }
        for row in result
    ]


async def get_session_messages(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
    limit: int = 50,
    offset: int = 0,
) -> list[ChatMessage]:
    # Fetch the latest `limit` messages (DESC), then reverse to ASC for display.
    stmt = (
        select(ChatMessage)
        .where(ChatMessage.shop_name == shop_name, ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    return list(reversed(result.scalars().all()))
