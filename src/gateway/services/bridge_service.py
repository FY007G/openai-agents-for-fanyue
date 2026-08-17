"""Bridge service — merchant-takeover state machine + mirror/inject.

A BridgeConversation maps a web chat session (session_id) to a merchant-side
channel conversation (e.g. the merchant's WhatsApp chat):

    status     active = merchant takeover in progress (AI paused by default)
               ended  = takeover finished, AI may resume
    ai_paused  whether the AI agent is paused during the takeover

State transitions:
    start_takeover  → active / ai_paused=True  (idempotent per session)
    end_takeover    → ended  / ai_paused=False
"""
import json
import logging
import re
import time

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.channels import get_adapter
from src.gateway.models.bridge_conversation import BridgeConversation
from src.gateway.models.chat_message import ChatMessage
from src.gateway.models.conversation_ref import ConversationRef
from src.gateway.models.merchant_channel_binding import MerchantChannelBinding
from src.gateway.models.shop_channel_config import ShopChannelConfig
from src.gateway.services.chat_service import get_or_create_conversation_ref

logger = logging.getLogger(__name__)

# A takeover auto-created by a human_handoff event before the merchant has
# reached in on any channel. channel="pending" means "handoff accepted; the AI
# keeps serving the web user until a merchant channel actually binds".
PENDING_CHANNEL = "pending"

# Auto-end an active takeover (and let the AI resume) when neither side has
# sent a message for this long. Compared on the DB clock (MySQL stores UTC),
# so never compare against datetime.now() here.
IDLE_TIMEOUT_SECONDS = 120

# How many of the most recent web-chat messages to push to the merchant when a
# pending takeover is lazy-bound, so they get the conversation context.
BINDING_HISTORY_LIMIT = 10

# ── In-memory inbound dedup ────────────────────────────────────────────────
# Channels redeliver webhooks on failure; key by the channel message id so a
# merchant reply is injected exactly once. Entries expire after a few minutes.
_SEEN_TTL_SECONDS = 600
_seen_messages: dict[str, float] = {}  # message_id -> monotonic timestamp


def _prune_seen(now: float) -> None:
    stale = [mid for mid, ts in _seen_messages.items() if now - ts > _SEEN_TTL_SECONDS]
    for mid in stale:
        _seen_messages.pop(mid, None)


def is_duplicate(message_id: str) -> bool:
    """Return True (and remember) if this message id was already handled."""
    if not message_id:
        return False
    now = time.monotonic()
    _prune_seen(now)
    if message_id in _seen_messages:
        return True
    _seen_messages[message_id] = now
    return False


# ── Lookups ────────────────────────────────────────────────────────────────

async def get_active_bridge(
    db: AsyncSession, shop_name: str, session_id: str
) -> BridgeConversation | None:
    stmt = (
        select(BridgeConversation)
        .where(
            BridgeConversation.shop_name == shop_name,
            BridgeConversation.session_id == session_id,
            BridgeConversation.status == "active",
        )
        .order_by(BridgeConversation.id.desc())
    )
    result = await db.execute(stmt)
    return result.scalars().first()


async def get_bridge_by_channel(
    db: AsyncSession, channel: str, recipient_id: str
) -> BridgeConversation | None:
    """Reverse lookup for inbound webhooks: merchant reply → web session."""
    stmt = (
        select(BridgeConversation)
        .where(
            BridgeConversation.channel == channel,
            BridgeConversation.channel_recipient_id == recipient_id,
            BridgeConversation.status == "active",
        )
        .order_by(BridgeConversation.id.desc())
    )
    result = await db.execute(stmt)
    return result.scalars().first()


# ── Merchant channel registry ─────────────────────────────────────────────
# Inbound webhooks only know (channel, recipient_id); to lazy-bind a pending
# takeover without letting one merchant claim another shop's handoff, we map
# that channel identity to the shop it belongs to. Registered whenever a
# takeover is started/bound with an explicit shop.

async def register_merchant_channel(
    db: AsyncSession, shop_name: str, channel: str, recipient_id: str
) -> None:
    """Remember that a merchant's channel identity belongs to a shop.

    Idempotent: safe to call on every takeover start/bind. If the same
    channel identity is reused for a different shop, the mapping is updated
    (the latest explicit binding wins).
    """
    stmt = (
        select(MerchantChannelBinding)
        .where(
            MerchantChannelBinding.channel == channel,
            MerchantChannelBinding.channel_recipient_id == recipient_id,
        )
        .limit(1)
    )
    existing = (await db.execute(stmt)).scalars().first()
    if existing is not None:
        if existing.shop_name != shop_name:
            existing.shop_name = shop_name
            await db.commit()
        return
    db.add(
        MerchantChannelBinding(
            shop_name=shop_name,
            channel=channel,
            channel_recipient_id=recipient_id,
        )
    )
    await db.commit()


async def get_shop_for_merchant(
    db: AsyncSession, channel: str, recipient_id: str
) -> str | None:
    """Resolve the shop a merchant channel identity belongs to, if known."""
    stmt = (
        select(MerchantChannelBinding.shop_name)
        .where(
            MerchantChannelBinding.channel == channel,
            MerchantChannelBinding.channel_recipient_id == recipient_id,
        )
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


# ── Merchant command routing (multi-session support) ───────────────────────
# Every mirrored message carries the bridge id as a short code ([#id]); the
# merchant can reply "#id 内容" to target a specific session, "列表" to list
# active/pending takeovers, "结束 #id" / "#id 结束" to end one.

def _extract_merchant_command(text: str) -> tuple[str, int | None, str]:
    """Parse a merchant reply into (command, bridge_id, payload).

    Commands:
      "列表" / "list"           → ("list", None, "")
      "查看 #28" / "历史 #28"    → ("view", 28, "")
      "监控 开/关"               → ("monitor", None, "on"/"off")
      "结束 #28" / "#28 结束"    → ("end", 28, "")
      "#28 内容" / "#28：内容"   → ("reply", 28, "内容")
      "#28" (alone)             → ("show", 28, "")
      anything else             → ("reply", None, text)  # legacy bare reply
    """
    t = text.strip()
    if not t:
        return ("reply", None, t)
    m = re.match(r"^会话列表(?:\s+(.+))?$", t)
    if m:
        return ("sessions", None, (m.group(1) or "").strip())
    if t.lower() in ("列表", "list", "查看列表", "菜单"):
        return ("list", None, "")
    m = re.match(r"^(查看|历史|history|view)\s*#?\s*(\d+)$", t, re.IGNORECASE)
    if m:
        return ("view", int(m.group(2)), "")
    m = re.match(r"^监控\s*(开|关|on|off|1|0)$", t, re.IGNORECASE)
    if m:
        value = m.group(1).lower()
        return ("monitor", None, "on" if value in ("开", "on", "1") else "off")
    if t == "转人工请求列表" or t.lower() in ("pending", "转人工"):
        return ("pending", None, "")
    m = re.match(r"^(关注|实时|订阅)\s*#?\s*(\d+)$", t, re.IGNORECASE)
    if m:
        return ("subscribe", int(m.group(2)), "")
    m = re.match(r"^(取消关注|取消实时|取消订阅)\s*#?\s*(\d+)$", t, re.IGNORECASE)
    if m:
        return ("unsubscribe", int(m.group(2)), "")
    m = re.match(r"^(结束|end)\s*#?\s*(\d+)$", t, re.IGNORECASE)
    if m:
        return ("end", int(m.group(2)), "")
    m = re.match(r"^#?\s*(\d+)\s+(结束|end)$", t, re.IGNORECASE)
    if m:
        return ("end", int(m.group(1)), "")
    m = re.match(r"^#\s*(\d+)\s*[:：]?\s*(.*)$", t, re.DOTALL)
    if m:
        bridge_id = int(m.group(1))
        payload = m.group(2).strip()
        return ("reply", bridge_id, payload) if payload else ("show", bridge_id, "")
    return ("reply", None, t)


def _format_bridge_line(bridge: BridgeConversation) -> str:
    status = "待接管" if bridge.channel == PENDING_CHANNEL else "接管中"
    customer = bridge.customer_id or "未知"
    line = f"[#{bridge.id}] 顾客: {customer} | 状态: {status}"
    summary = (bridge.summary or "").strip()
    if summary:
        line += f" | 摘要: {summary[:40]}"
    return line


async def _notify_merchant(
    db: AsyncSession, channel: str, recipient_id: str, text: str
) -> None:
    """Push a standalone text to the merchant (commands / confirmations)."""
    adapter = get_adapter(channel)
    if adapter is None or not recipient_id:
        return
    try:
        await adapter.send_text(recipient_id, text)
    except Exception:
        logger.exception(
            "[Bridge] notify merchant failed channel=%s recipient=%s",
            channel, recipient_id,
        )


async def _resolve_owned_bridge(
    db: AsyncSession, channel: str, recipient_id: str, bridge_id: int
) -> tuple[BridgeConversation | None, bool]:
    """Resolve a bridge the merchant explicitly targeted by short code.

    Returns (bridge, was_pending). Active bridges owned by this merchant
    channel match directly; pending bridges in the merchant's shop are bound
    on demand (the targeted reply simultaneously takes over that handoff).
    """
    stmt = (
        select(BridgeConversation)
        .where(
            BridgeConversation.id == bridge_id,
            BridgeConversation.status == "active",
            BridgeConversation.channel == channel,
            BridgeConversation.channel_recipient_id == recipient_id,
        )
        .limit(1)
    )
    bridge = (await db.execute(stmt)).scalars().first()
    if bridge is not None:
        return bridge, False

    shop_name = await get_shop_for_merchant(db, channel, recipient_id)
    if not shop_name:
        return None, False
    stmt = (
        select(BridgeConversation)
        .where(
            BridgeConversation.id == bridge_id,
            BridgeConversation.status == "active",
            BridgeConversation.channel == PENDING_CHANNEL,
            BridgeConversation.shop_name == shop_name,
        )
        .limit(1)
    )
    bridge = (await db.execute(stmt)).scalars().first()
    if bridge is None:
        return None, False
    bridge.channel = channel
    bridge.channel_recipient_id = recipient_id
    bridge.ai_paused = True
    await db.commit()
    await db.refresh(bridge)
    await register_merchant_channel(db, shop_name, channel, recipient_id)
    logger.info(
        "[Bridge] Targeted pending takeover bound: session=%s channel=%s recipient=%s",
        bridge.session_id, channel, recipient_id,
    )
    return bridge, True


async def _send_session_list(
    db: AsyncSession, channel: str, recipient_id: str
) -> None:
    """Send the merchant a list of their active/pending takeovers."""
    shop_name = await get_shop_for_merchant(db, channel, recipient_id)
    if shop_name:
        stmt = select(BridgeConversation).where(
            BridgeConversation.status == "active",
            BridgeConversation.shop_name == shop_name,
        )
    else:
        stmt = select(BridgeConversation).where(
            BridgeConversation.status == "active",
            BridgeConversation.channel == channel,
            BridgeConversation.channel_recipient_id == recipient_id,
        )
    stmt = stmt.order_by(BridgeConversation.id.asc())
    bridges = (await db.execute(stmt)).scalars().all()
    sections = []
    if bridges:
        lines = ["【转人工/接管】"]
        lines.extend(_format_bridge_line(b) for b in bridges)
        sections.append("\n".join(lines))
    if shop_name:
        recent = await _recent_session_refs(db, shop_name)
        if recent:
            lines = ["【最近活跃会话】"]
            for ref, last_at in recent:
                ts = last_at.strftime("%m-%d %H:%M") if last_at else "?"
                lines.append(f"[会话#{ref.id}] {ref.session_id}（{ts}）")
            lines.append("查看 #编号 看聊天记录")
            sections.append("\n".join(lines))
    if not sections:
        text = "当前没有待处理的人工会话。"
    else:
        text = "\n".join(sections) + "\n回复 #编号 内容 接管/回复；结束 #编号 结束；监控 开/关"
    await _notify_merchant(db, channel, recipient_id, text)


async def _send_pending_list(
    db: AsyncSession, channel: str, recipient_id: str
) -> None:
    """List users currently requesting a human handoff (pending takeovers)."""
    shop_name = await get_shop_for_merchant(db, channel, recipient_id)
    stmt = select(BridgeConversation).where(
        BridgeConversation.status == "active",
        BridgeConversation.channel == PENDING_CHANNEL,
    )
    if shop_name:
        stmt = stmt.where(BridgeConversation.shop_name == shop_name)
    stmt = stmt.order_by(BridgeConversation.id.asc())
    bridges = (await db.execute(stmt)).scalars().all()
    if not bridges:
        text = "当前没有转人工请求。"
    else:
        lines = ["当前转人工请求（pending）："]
        for b in bridges:
            customer = b.customer_id or "未知"
            summary = (b.summary or "").strip()[:40]
            line = f"[接管#{b.id}] 顾客: {customer}"
            if summary:
                line += f" | 摘要: {summary}"
            lines.append(line)
        lines.append("回复 #接管号 内容 接管；查看 #会话号 看记录")
        text = "\n".join(lines)
    await _notify_merchant(db, channel, recipient_id, text)


async def _send_session_list_by_customer(
    db: AsyncSession, channel: str, recipient_id: str, keyword: str
) -> None:
    """List sessions, optionally filtered by customer id/keyword."""
    shop_name = await get_shop_for_merchant(db, channel, recipient_id)
    if not shop_name:
        await _notify_merchant(db, channel, recipient_id, "店铺未登记，无法查询会话列表。")
        return
    stmt = (
        select(ConversationRef, func.max(ChatMessage.created_at).label("last_at"))
        .join(
            ChatMessage,
            and_(
                ChatMessage.shop_name == ConversationRef.shop_name,
                ChatMessage.session_id == ConversationRef.session_id,
            ),
        )
        .where(ConversationRef.shop_name == shop_name)
        .group_by(ConversationRef.id)
        .order_by(func.max(ChatMessage.created_at).desc())
        .limit(20)
    )
    if keyword:
        stmt = stmt.where(ConversationRef.customer_id.like(f"%{keyword}%"))
    rows = (await db.execute(stmt)).all()
    if not rows:
        text = f"没有找到匹配的会话{f'（关键词: {keyword}）' if keyword else ''}。"
    else:
        lines = [f"会话列表（{keyword or '全部'}）："]
        for ref, last_at in rows:
            ts = last_at.strftime("%m-%d %H:%M") if last_at else "?"
            customer = ref.customer_id or "未知"
            lines.append(
                f"[会话#{ref.id}] 顾客: {customer} | {ref.session_id}（{ts}）"
            )
        lines.append("查看 #编号 看记录；关注 #编号 实时查看")
        text = "\n".join(lines)
    await _notify_merchant(db, channel, recipient_id, text)


async def _notify_new_handoff(db: AsyncSession, bridge: BridgeConversation) -> None:
    """Tell the merchant's registered channels about a newly created handoff."""
    try:
        stmt = select(MerchantChannelBinding).where(
            MerchantChannelBinding.shop_name == bridge.shop_name
        )
        bindings = (await db.execute(stmt)).scalars().all()
    except Exception:
        logger.exception("[Bridge] failed to load merchant bindings for shop=%s", bridge.shop_name)
        return
    if not bindings:
        return
    customer = bridge.customer_id or "未知"
    summary = (bridge.summary or "").strip() or "无"
    text = (
        f"【新转人工 #{bridge.id}】顾客: {customer}，摘要: {summary}\n"
        f"回复 #{bridge.id} 内容 接管并回复；回复“列表”查看全部。"
    )
    for binding in bindings:
        await _notify_merchant(db, binding.channel, binding.channel_recipient_id, text)


# ── Session viewing + monitor mode ─────────────────────────────────────────
# conversation_ref gives every session a short code; "查看 #id" pulls recent
# history to the merchant, and monitor mode mirrors all sessions in real time.

async def get_shop_monitor_enabled(db: AsyncSession, shop_name: str) -> bool:
    cfg = (
        await db.execute(
            select(ShopChannelConfig).where(ShopChannelConfig.shop_name == shop_name)
        )
    ).scalars().first()
    return bool(cfg and cfg.monitor_enabled)


async def set_shop_monitor_enabled(
    db: AsyncSession, shop_name: str, enabled: bool
) -> None:
    cfg = (
        await db.execute(
            select(ShopChannelConfig).where(ShopChannelConfig.shop_name == shop_name)
        )
    ).scalars().first()
    if cfg is not None:
        cfg.monitor_enabled = enabled
    else:
        db.add(ShopChannelConfig(shop_name=shop_name, monitor_enabled=enabled))
    await db.commit()


async def _resolve_short_code_session(
    db: AsyncSession, channel: str, recipient_id: str, short_code: int
) -> tuple[str, str] | None:
    """Resolve a merchant-facing short code to (shop_name, session_id).

    Prefers conversation_ref (the session registry); falls back to bridge ids
    so takeover notifications (#bridge.id) remain addressable by 查看/历史.
    """
    shop_name = await get_shop_for_merchant(db, channel, recipient_id)
    stmt = select(ConversationRef).where(ConversationRef.id == short_code)
    if shop_name:
        stmt = stmt.where(ConversationRef.shop_name == shop_name)
    ref = (await db.execute(stmt)).scalars().first()
    if ref is not None:
        return ref.shop_name, ref.session_id

    stmt = select(BridgeConversation).where(
        BridgeConversation.id == short_code,
        BridgeConversation.status == "active",
    )
    if shop_name:
        stmt = stmt.where(BridgeConversation.shop_name == shop_name)
    bridge = (await db.execute(stmt)).scalars().first()
    if bridge is not None:
        return bridge.shop_name, bridge.session_id
    return None


def _format_view_line(msg: ChatMessage) -> str | None:
    """Render one chat message as a merchant-readable line (for 查看/历史)."""
    if msg.role == "user":
        return f"用户: {msg.content or ''}"
    if msg.role == "assistant":
        if msg.agent_name == "human":
            return f"商家: {msg.content or ''}"
        return f"AI: {msg.content or ''}"
    if msg.role == "message":
        try:
            data_obj = json.loads(msg.content or "{}")
        except (json.JSONDecodeError, TypeError):
            data_obj = {}
        text = data_obj.get("text")
        if text:
            return f"AI: {text}"
    return None


async def _format_session_history(
    db: AsyncSession, shop_name: str, session_id: str, limit: int = 20
) -> list[str]:
    stmt = (
        select(ChatMessage)
        .where(
            ChatMessage.shop_name == shop_name,
            ChatMessage.session_id == session_id,
        )
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(limit)
    )
    messages = list(reversed((await db.execute(stmt)).scalars().all()))
    return [line for line in (_format_view_line(m) for m in messages) if line]


async def _recent_session_refs(
    db: AsyncSession, shop_name: str, limit: int = 8
) -> list[tuple[ConversationRef, object]]:
    """Most recently active conversation_ref rows for a shop."""
    stmt = (
        select(ConversationRef, func.max(ChatMessage.created_at).label("last_at"))
        .join(
            ChatMessage,
            and_(
                ChatMessage.shop_name == ConversationRef.shop_name,
                ChatMessage.session_id == ConversationRef.session_id,
            ),
        )
        .where(ConversationRef.shop_name == shop_name)
        .group_by(ConversationRef.id)
        .order_by(func.max(ChatMessage.created_at).desc())
        .limit(limit)
    )
    return [(row[0], row[1]) for row in (await db.execute(stmt)).all()]


async def mirror_session_message(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
    text: str,
    role: str,
) -> None:
    """Live mirror: push a web-chat message to the shop's merchant channels
    with a [会话#id] short code. No-op unless global monitor mode is enabled
    or the session is explicitly subscribed (关注 #id)."""
    monitor_on = await get_shop_monitor_enabled(db, shop_name)
    subscribed = await is_session_subscribed(db, shop_name, session_id)
    if not (monitor_on or subscribed):
        return
    try:
        short_code = await get_or_create_conversation_ref(db, shop_name, session_id)
    except Exception:
        logger.exception(
            "[Bridge] monitor mirror: failed to register conversation shop=%s session=%s",
            shop_name, session_id,
        )
        return
    prefix = (
        f"[会话#{short_code}] 用户: " if role == "user"
        else f"[会话#{short_code}] AI: "
    )
    stmt = select(MerchantChannelBinding).where(
        MerchantChannelBinding.shop_name == shop_name
    )
    bindings = (await db.execute(stmt)).scalars().all()
    for binding in bindings:
        adapter = get_adapter(binding.channel)
        if adapter is None or not binding.channel_recipient_id:
            continue
        try:
            await adapter.send_text(binding.channel_recipient_id, f"{prefix}{text}")
        except Exception:
            logger.exception(
                "[Bridge] monitor mirror failed channel=%s recipient=%s",
                binding.channel, binding.channel_recipient_id,
            )


async def is_session_subscribed(
    db: AsyncSession, shop_name: str, session_id: str
) -> bool:
    ref = (
        await db.execute(
            select(ConversationRef).where(
                ConversationRef.shop_name == shop_name,
                ConversationRef.session_id == session_id,
            )
        )
    ).scalars().first()
    return bool(ref and ref.subscribed)


async def set_session_subscribed(
    db: AsyncSession, shop_name: str, session_id: str, subscribed: bool
) -> bool:
    ref = (
        await db.execute(
            select(ConversationRef).where(
                ConversationRef.shop_name == shop_name,
                ConversationRef.session_id == session_id,
            )
        )
    ).scalars().first()
    if ref is None:
        return False
    ref.subscribed = subscribed
    await db.commit()
    return True


async def notify_new_session(
    db: AsyncSession,
    shop_name: str,
    ref_id: int,
    customer_id: str | None,
    first_message: str,
) -> None:
    """Compact "new session" notification (default, low-noise view).

    Instead of streaming every conversation message, the merchant gets one
    line per newly opened session and can opt into details on demand
    (查看 #id / 关注 #id / 会话列表).
    """
    stmt = select(MerchantChannelBinding).where(
        MerchantChannelBinding.shop_name == shop_name
    )
    bindings = (await db.execute(stmt)).scalars().all()
    if not bindings:
        return
    customer = customer_id or "未知"
    snippet = (first_message or "").strip().replace("\n", " ")[:50]
    text = (
        f"【新会话 #{ref_id}】顾客 {customer} 与 Agent 开启会话\n"
        f"内容: {snippet}\n"
        "查看 #id 看记录；关注 #id 实时查看；会话列表 查看全部"
    )
    for binding in bindings:
        await _notify_merchant(db, binding.channel, binding.channel_recipient_id, text)


# ── Takeover focus (bare replies stay on the last targeted session) ─────────

async def _get_focused_bridge(
    db: AsyncSession, channel: str, recipient_id: str
) -> BridgeConversation | None:
    binding = (
        await db.execute(
            select(MerchantChannelBinding).where(
                MerchantChannelBinding.channel == channel,
                MerchantChannelBinding.channel_recipient_id == recipient_id,
            )
        )
    ).scalars().first()
    if binding is None or binding.focused_bridge_id is None:
        return None
    bridge = (
        await db.execute(
            select(BridgeConversation).where(
                BridgeConversation.id == binding.focused_bridge_id,
                BridgeConversation.status == "active",
                BridgeConversation.channel == channel,
                BridgeConversation.channel_recipient_id == recipient_id,
            )
        )
    ).scalars().first()
    return bridge


async def _set_focus(
    db: AsyncSession, channel: str, recipient_id: str, bridge_id: int
) -> None:
    binding = (
        await db.execute(
            select(MerchantChannelBinding).where(
                MerchantChannelBinding.channel == channel,
                MerchantChannelBinding.channel_recipient_id == recipient_id,
            )
        )
    ).scalars().first()
    if binding is None:
        return
    binding.focused_bridge_id = bridge_id
    await db.commit()


async def _clear_focus_if_matches(
    db: AsyncSession, channel: str, recipient_id: str, bridge_id: int
) -> None:
    binding = (
        await db.execute(
            select(MerchantChannelBinding).where(
                MerchantChannelBinding.channel == channel,
                MerchantChannelBinding.channel_recipient_id == recipient_id,
            )
        )
    ).scalars().first()
    if binding is not None and binding.focused_bridge_id == bridge_id:
        binding.focused_bridge_id = None
        await db.commit()


# ── State machine ──────────────────────────────────────────────────────────

async def start_takeover(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
    channel: str,
    channel_recipient_id: str,
    ai_paused: bool = True,
    summary: str | None = None,
) -> BridgeConversation:
    """Open (or re-open) a merchant takeover for a session. Idempotent."""
    existing = await get_active_bridge(db, shop_name, session_id)
    if existing is not None:
        existing.channel = channel
        existing.channel_recipient_id = channel_recipient_id
        existing.ai_paused = ai_paused
        existing.status = "active"
        if summary is not None:
            existing.summary = summary
        await db.commit()
        await db.refresh(existing)
        await register_merchant_channel(db, shop_name, channel, channel_recipient_id)
        return existing

    bridge = BridgeConversation(
        shop_name=shop_name,
        session_id=session_id,
        channel=channel,
        channel_recipient_id=channel_recipient_id,
        status="active",
        ai_paused=ai_paused,
        summary=summary,
    )
    db.add(bridge)
    await db.commit()
    await db.refresh(bridge)
    await register_merchant_channel(db, shop_name, channel, channel_recipient_id)
    return bridge


async def end_takeover(db: AsyncSession, shop_name: str, session_id: str) -> BridgeConversation | None:
    """Finish the takeover and hand the session back to the AI."""
    bridge = await get_active_bridge(db, shop_name, session_id)
    if bridge is None:
        return None
    bridge.status = "ended"
    bridge.ai_paused = False
    await db.commit()
    await db.refresh(bridge)
    return bridge


# ── Idle timeout (auto-resume AI after silence) ────────────────────────────

async def touch_activity(db: AsyncSession, bridge_id: int) -> None:
    """Record a message activity on the bridge (DB clock)."""
    await db.execute(
        update(BridgeConversation)
        .where(BridgeConversation.id == bridge_id)
        .values(updated_at=func.now())
    )
    await db.commit()


async def expire_idle_takeover(db: AsyncSession, shop_name: str, session_id: str) -> bool:
    """Auto-end an active takeover idle for > IDLE_TIMEOUT_SECONDS.

    Both the user and the merchant count as activity (any chat message keeps
    the takeover alive). Compared on the DB clock so MySQL's UTC storage
    cannot skew the result. Returns True if a takeover was expired.
    """
    # TIMESTAMPDIFF avoids MySQL's numeric DATETIME subtraction, which is
    # wrong across hour boundaries (e.g. 13:00:00 - 12:59:00 => 4100, not 60).
    idle_expr = (
        func.timestampdiff(
            text("SECOND"), BridgeConversation.updated_at, func.now()
        )
        > IDLE_TIMEOUT_SECONDS
    )
    stmt = (
        select(BridgeConversation)
        .where(
            BridgeConversation.shop_name == shop_name,
            BridgeConversation.session_id == session_id,
            BridgeConversation.status == "active",
            # Pending bridges have not been bound by a merchant yet — the idle
            # timeout must not silently discard a handoff the merchant hasn't
            # answered. Only bound takeovers auto-end on silence.
            BridgeConversation.channel != PENDING_CHANNEL,
            idle_expr,
        )
        .limit(1)
    )
    bridge = (await db.execute(stmt)).scalars().first()
    if bridge is None:
        return False
    bridge.status = "ended"
    bridge.ai_paused = False
    await db.commit()
    await db.refresh(bridge)
    logger.info(
        "[Bridge] Idle takeover auto-ended (timeout=%ss): shop=%s session=%s",
        IDLE_TIMEOUT_SECONDS, shop_name, session_id,
    )
    return True


# ── Auto takeover (triggered by human_handoff event, no API call) ───────────

async def auto_start_from_handoff(
    db: AsyncSession,
    shop_name: str,
    session_id: str,
    summary: str | None = None,
    customer_id: str | None = None,
) -> BridgeConversation | None:
    """Create a pending takeover when the Agent emits a human_handoff event.

    The merchant channel is unknown at this point, so the bridge starts with
    channel=PENDING_CHANNEL and ai_paused=False: the AI keeps serving the web
    user until a merchant actually binds a channel and replies — only then the
    AI stops and the merchant talks to the customer directly. The conversation
    summary and customer identity are stored so a lazy-bind merchant can be
    sent an intro with context when they reach in.
    """
    existing = await get_active_bridge(db, shop_name, session_id)
    if existing is not None:
        if summary is not None:
            existing.summary = summary
        if customer_id is not None:
            existing.customer_id = customer_id
        await db.commit()
        await db.refresh(existing)
        return existing
    bridge = BridgeConversation(
        shop_name=shop_name,
        session_id=session_id,
        channel=PENDING_CHANNEL,
        channel_recipient_id=None,
        status="active",
        ai_paused=False,
        summary=summary,
        customer_id=customer_id,
    )
    db.add(bridge)
    await db.commit()
    await db.refresh(bridge)
    logger.info("[Bridge] Auto takeover created (pending) for session=%s", session_id)
    await _notify_new_handoff(db, bridge)
    return bridge


async def bind_pending_bridge(
    db: AsyncSession,
    channel: str,
    recipient_id: str,
    shop_name: str | None = None,
) -> BridgeConversation | None:
    """Bind the oldest pending takeover to the channel a merchant just reached
    in on (FIFO — the merchant answers handoff requests one by one). Pauses the
    AI the moment the merchant is actually connected.

    When the merchant's channel identity is registered to a shop, only that
    shop's pending takeovers are candidates. Unknown identities fall back to
    global FIFO so single-merchant demos keep working, but the mismatch is
    logged loudly.
    """
    if shop_name is None:
        shop_name = await get_shop_for_merchant(db, channel, recipient_id)
    stmt = (
        select(BridgeConversation)
        .where(
            BridgeConversation.status == "active",
            BridgeConversation.channel == PENDING_CHANNEL,
        )
        .order_by(BridgeConversation.id.asc())
        .limit(1)
    )
    if shop_name is not None:
        stmt = stmt.where(BridgeConversation.shop_name == shop_name)
    else:
        logger.warning(
            "[Bridge] No merchant binding for channel=%s recipient=%s — "
            "falling back to global FIFO pending takeover",
            channel, recipient_id,
        )
    bridge = (await db.execute(stmt)).scalars().first()
    if bridge is None:
        return None
    bridge.channel = channel
    bridge.channel_recipient_id = recipient_id
    bridge.ai_paused = True
    await db.commit()
    await db.refresh(bridge)
    await register_merchant_channel(db, bridge.shop_name, channel, recipient_id)
    logger.info(
        "[Bridge] Pending takeover bound: session=%s channel=%s recipient=%s",
        bridge.session_id, channel, recipient_id,
    )
    return bridge


# ── Binding context (intro + recent history for the merchant) ──────────────

def _format_history_line(msg: ChatMessage) -> str | None:
    """Render one persisted chat message as a merchant-readable line.

    Returns None for events the merchant shouldn't see (tool calls, handoff
    cards, previous human replies they already sent, ...).
    """
    if msg.role == "user":
        return f"用户: {msg.content or ''}"
    if msg.role == "assistant":
        if msg.agent_name == "human":
            return None  # a previous merchant reply — the merchant already saw it
        return f"AI: {msg.content or ''}"
    if msg.role == "message":
        try:
            data_obj = json.loads(msg.content or "{}")
        except (json.JSONDecodeError, TypeError):
            data_obj = {}
        text = data_obj.get("text")
        if text:
            return f"AI: {text}"
    return None


async def push_binding_context_to_merchant(db: AsyncSession, bridge: BridgeConversation) -> None:
    """After a lazy bind, send the merchant an intro + the recent conversation.

    Non-fatal: any mirroring failure is logged and never breaks the takeover.
    """
    adapter = get_adapter(bridge.channel)
    if adapter is None or not bridge.channel_recipient_id:
        logger.warning(
            "[Bridge] binding context skipped: no adapter/recipient channel=%s",
            bridge.channel,
        )
        return
    intro = f"已接管新的人工服务请求 [#{bridge.id}]。"
    context_lines = []
    if bridge.customer_id:
        customer_label = (
            f"顾客邮箱: {bridge.customer_id}"
            if "@" in bridge.customer_id
            else f"顾客: {bridge.customer_id}"
        )
        context_lines.append(customer_label)
    if bridge.summary:
        context_lines.append(f"摘要: {bridge.summary}")
    if context_lines:
        intro = f"{intro}\n" + "\n".join(context_lines)
    stmt = (
        select(ChatMessage)
        .where(
            ChatMessage.shop_name == bridge.shop_name,
            ChatMessage.session_id == bridge.session_id,
        )
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(BINDING_HISTORY_LIMIT)
    )
    result = await db.execute(stmt)
    messages = list(reversed(result.scalars().all()))
    lines = [line for line in (_format_history_line(m) for m in messages) if line]
    for text in [intro, *lines]:
        try:
            ok = await adapter.send_text(bridge.channel_recipient_id, text)
            if not ok:
                logger.warning("[Bridge] binding context send failed (non-fatal): %r", text[:60])
        except Exception:
            logger.exception("[Bridge] binding context send raised (non-fatal): %r", text[:60])


# ── Mirror (web → merchant channel) ────────────────────────────────────────

async def mirror_to_channel(bridge: BridgeConversation, text: str, role: str) -> bool:
    """Push a web-chat message to the merchant's channel conversation.

    Non-fatal: returns False on any failure (no adapter, no recipient,
    channel API error) and never raises.
    """
    adapter = get_adapter(bridge.channel)
    if adapter is None or not bridge.channel_recipient_id:
        logger.warning(
            "[Bridge] mirror skipped: no adapter/recipient for channel=%s", bridge.channel
        )
        return False
    if role == "user":
        prefix = f"[#{bridge.id}] 用户: "
    elif role == "assistant":
        prefix = f"[#{bridge.id}] AI: "
    else:
        prefix = ""
    try:
        return await adapter.send_text(bridge.channel_recipient_id, f"{prefix}{text}")
    except Exception:
        logger.exception("[Bridge] mirror_to_channel failed: session=%s", bridge.session_id)
        return False


# ── Inject (merchant channel → web session) ────────────────────────────────

async def inject_merchant_reply(
    db: AsyncSession, shop_name: str, session_id: str, text: str
) -> ChatMessage:
    """Persist a merchant reply into the web chat history.

    Stored as role="assistant" with agent_name="human" so the frontend renders
    it like an AI reply but marks it as a real human taking over the chat.
    """
    msg = ChatMessage(
        shop_name=shop_name,
        session_id=session_id,
        role="assistant",
        content=text,
        agent_name="human",
    )
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    return msg


async def handle_merchant_reply(
    db: AsyncSession,
    channel: str,
    recipient_id: str,
    text: str,
    message_id: str,
) -> dict | None:
    """Full inbound path for a merchant reply on any channel.

    Dedup → route (targeted short code / list / end / bare) → inject into web
    history. Returns {"shop_name", "session_id"} on injected replies,
    {"command": ...} for routed commands, None if ignored.
    """
    if is_duplicate(message_id):
        logger.info("[Bridge] Duplicate webhook message id=%s — skipped", message_id)
        return None

    command, bridge_id, payload = _extract_merchant_command(text)

    if command == "list":
        await _send_session_list(db, channel, recipient_id)
        return {"command": "list"}

    if command == "view":
        resolved = await _resolve_short_code_session(
            db, channel, recipient_id, bridge_id
        )
        if resolved is None:
            await _notify_merchant(
                db, channel, recipient_id,
                f"未找到会话 #{bridge_id}，回复“列表”查看可用的会话编号。",
            )
            return None
        shop_name, session_id = resolved
        lines = await _format_session_history(db, shop_name, session_id)
        if lines:
            text = f"会话 #{bridge_id}（{session_id}）最近记录：\n" + "\n".join(lines)
        else:
            text = f"会话 #{bridge_id}（{session_id}）暂无聊天记录。"
        await _notify_merchant(db, channel, recipient_id, text)
        return {
            "command": "view",
            "shop_name": shop_name,
            "session_id": session_id,
        }

    if command == "monitor":
        shop_name = await get_shop_for_merchant(db, channel, recipient_id)
        if not shop_name:
            await _notify_merchant(
                db, channel, recipient_id, "店铺未登记，无法切换监控模式。"
            )
            return None
        enabled = payload == "on"
        await set_shop_monitor_enabled(db, shop_name, enabled)
        await _notify_merchant(
            db, channel, recipient_id,
            f"监控已{'开启' if enabled else '关闭'}。开启后所有会话实时镜像到本渠道。",
        )
        return {"command": "monitor", "enabled": enabled, "shop_name": shop_name}

    if command == "pending":
        await _send_pending_list(db, channel, recipient_id)
        return {"command": "pending"}

    if command == "sessions":
        await _send_session_list_by_customer(db, channel, recipient_id, payload)
        return {"command": "sessions"}

    if command in ("subscribe", "unsubscribe"):
        enabled = command == "subscribe"
        resolved = await _resolve_short_code_session(
            db, channel, recipient_id, bridge_id
        )
        if resolved is None:
            await _notify_merchant(
                db, channel, recipient_id,
                f"未找到会话 #{bridge_id}，回复“会话列表”查看。",
            )
            return None
        shop_name, session_id = resolved
        ok = await set_session_subscribed(db, shop_name, session_id, enabled)
        if not ok:
            await _notify_merchant(
                db, channel, recipient_id,
                f"会话 #{bridge_id} 未登记，无法订阅。",
            )
            return None
        await _notify_merchant(
            db, channel, recipient_id,
            f"已{'订阅' if enabled else '取消订阅'}会话 #{bridge_id} 的实时内容。",
        )
        return {
            "command": command,
            "enabled": enabled,
            "shop_name": shop_name,
            "session_id": session_id,
        }

    if command == "end":
        bridge, _ = await _resolve_owned_bridge(
            db, channel, recipient_id, bridge_id
        )
        if bridge is None:
            await _notify_merchant(
                db, channel, recipient_id,
                f"未找到可操作的会话 #{bridge_id}，回复“列表”查看。",
            )
            return None
        await end_takeover(db, bridge.shop_name, bridge.session_id)
        await _clear_focus_if_matches(db, channel, recipient_id, bridge.id)
        await _notify_merchant(
            db, channel, recipient_id,
            f"已结束会话 #{bridge_id}，AI 已恢复。",
        )
        return {
            "command": "end",
            "shop_name": bridge.shop_name,
            "session_id": bridge.session_id,
        }

    if command == "show":
        bridge, _ = await _resolve_owned_bridge(
            db, channel, recipient_id, bridge_id
        )
        if bridge is None:
            await _notify_merchant(
                db, channel, recipient_id,
                f"未找到可操作的会话 #{bridge_id}，回复“列表”查看。",
            )
            return None
        await _notify_merchant(
            db, channel, recipient_id, _format_bridge_line(bridge)
        )
        return None

    if bridge_id is not None:
        # Targeted reply: "#28 内容" — reply to (or take over) that session.
        bridge, was_pending = await _resolve_owned_bridge(
            db, channel, recipient_id, bridge_id
        )
        if bridge is None:
            await _notify_merchant(
                db, channel, recipient_id,
                f"未找到可操作的会话 #{bridge_id}，回复“列表”查看。",
            )
            return None
        if was_pending:
            await push_binding_context_to_merchant(db, bridge)
        await inject_merchant_reply(db, bridge.shop_name, bridge.session_id, payload)
        await touch_activity(db, bridge.id)
        await _set_focus(db, channel, recipient_id, bridge.id)
        logger.info(
            "[Bridge] Merchant reply injected (targeted #%s): shop=%s session=%s channel=%s",
            bridge.id, bridge.shop_name, bridge.session_id, channel,
        )
        return {"shop_name": bridge.shop_name, "session_id": bridge.session_id}

    # Bare reply: prefer the merchant's focused takeover, then fall back to
    # the latest active bridge, or lazily bind the oldest pending takeover.
    bridge = await _get_focused_bridge(db, channel, recipient_id)
    if bridge is None:
        bridge = await get_bridge_by_channel(db, channel, recipient_id)
    if bridge is None:
        shop_name = await get_shop_for_merchant(db, channel, recipient_id)
        bridge = await bind_pending_bridge(
            db, channel, recipient_id, shop_name=shop_name
        )
        if bridge is None:
            logger.info(
                "[Bridge] No active bridge for channel=%s recipient=%s — ignoring",
                channel, recipient_id,
            )
            return None
        await push_binding_context_to_merchant(db, bridge)
    await inject_merchant_reply(db, bridge.shop_name, bridge.session_id, payload)
    await touch_activity(db, bridge.id)
    await _set_focus(db, channel, recipient_id, bridge.id)
    logger.info(
        "[Bridge] Merchant reply injected: shop=%s session=%s channel=%s",
        bridge.shop_name, bridge.session_id, channel,
    )
    return {"shop_name": bridge.shop_name, "session_id": bridge.session_id}
