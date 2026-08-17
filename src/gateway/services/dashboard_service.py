"""Dashboard service — aggregation queries for the 3-tab management dashboard."""
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    and_,
    case,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.models.chat_message import ChatMessage
from src.gateway.models.event_analysis import ActionLogRecord, EventStreamRecord
from src.gateway.models.tracking import ActionFeedback, BehaviorEvent
from src.gateway.schemas.dashboard import (
    AiDecisionOut,
    BehaviorInsightOut,
    BehaviorSignalOut,
    DailyActionOut,
    DailyServiceOut,
    DecisionActionOut,
    FunnelStageOut,
    OutreachActionOut,
    ProductCardImpressionOut,
    ProductCardsStatsResponse,
    SalesValueOut,
    ServiceValueOut,
    ToolUsageOut,
    TopProductOut,
)

logger = logging.getLogger(__name__)


def _days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _compare_rate(current: int, previous: int) -> float:
    if previous == 0:
        return 0.0
    return round((current - previous) / previous * 100, 2)


def _json_parse(val: str | None):
    if not val:
        return val
    try:
        return json.loads(val)
    except (json.JSONDecodeError, TypeError):
        return val


# ── Behavior Signals ──────────────────────────────────────────────

TRIGGER_TO_INSIGHT = {
    "high_intent": ("repeated_product_view", "消费者多次浏览同一商品，显示强购买意愿"),
    "count_threshold": ("comparison_shopping", "消费者浏览多个同类商品，处于比价阶段"),
    "timeout": ("session_churn", "消费者长时间未操作，会话流失风险"),
    "checkout_abandoned": ("checkout_abandoned", "消费者开始结账但未完成支付"),
    "cart_abandoned": ("cart_abandoned", "消费者加入购物车但未继续结账"),
    "batch_analysis": ("batch_analysis", "AI 批量分析消费者行为"),
}


async def get_behavior_signals(
    db: AsyncSession,
    shop: str,
    days: int = 7,
) -> dict:
    cutoff = _days_ago(days)
    prev_cutoff = _days_ago(days * 2)

    # Core counts
    active_visitors = await db.scalar(
        select(func.count(func.distinct(BehaviorEvent.session_id)))
        .where(BehaviorEvent.shop == shop, BehaviorEvent.created_at >= cutoff)
    ) or 0

    product_views = await db.scalar(
        select(func.count())
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "product_view",
            BehaviorEvent.created_at >= cutoff,
        )
    ) or 0

    add_to_cart_count = await db.scalar(
        select(func.count())
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "add_to_cart",
            BehaviorEvent.created_at >= cutoff,
        )
    ) or 0

    searches = await db.scalar(
        select(func.count())
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "search",
            BehaviorEvent.created_at >= cutoff,
        )
    ) or 0

    zero_result_searches = await db.scalar(
        select(func.count())
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "search",
            or_(BehaviorEvent.query == "", BehaviorEvent.query.is_(None)),
            BehaviorEvent.created_at >= cutoff,
        )
    ) or 0

    # Cart abandoned: sessions with add_to_cart but no checkout_start
    add_to_cart_sessions_subq = (
        select(func.distinct(BehaviorEvent.session_id).label("session_id"))
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "add_to_cart",
            BehaviorEvent.created_at >= cutoff,
        )
        .subquery()
    )
    checkout_session_subq = (
        select(func.distinct(BehaviorEvent.session_id).label("session_id"))
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "checkout_start",
            BehaviorEvent.created_at >= cutoff,
        )
        .subquery()
    )
    cart_abandoned = await db.scalar(
        select(func.count())
        .select_from(add_to_cart_sessions_subq)
        .where(add_to_cart_sessions_subq.c.session_id.not_in(select(checkout_session_subq.c.session_id)))
    ) or 0

    # Checkout abandoned: sessions with checkout_start but no purchase
    checkout_start_subq = (
        select(func.distinct(BehaviorEvent.session_id).label("session_id"))
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "checkout_start",
            BehaviorEvent.created_at >= cutoff,
        )
        .subquery()
    )
    purchase_subq = (
        select(func.distinct(BehaviorEvent.session_id).label("session_id"))
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "purchase",
            BehaviorEvent.created_at >= cutoff,
        )
        .subquery()
    )
    checkout_abandoned = await db.scalar(
        select(func.count())
        .select_from(checkout_start_subq)
        .where(checkout_start_subq.c.session_id.not_in(select(purchase_subq.c.session_id)))
    ) or 0

    # Previous-period counts for compare_rate (rolling window: [days*2, days) ago)
    prev_active_visitors = await db.scalar(
        select(func.count(func.distinct(BehaviorEvent.session_id)))
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.created_at >= prev_cutoff,
            BehaviorEvent.created_at < cutoff,
        )
    ) or 0

    prev_product_views = await db.scalar(
        select(func.count())
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "product_view",
            BehaviorEvent.created_at >= prev_cutoff,
            BehaviorEvent.created_at < cutoff,
        )
    ) or 0

    prev_add_to_cart_count = await db.scalar(
        select(func.count())
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == "add_to_cart",
            BehaviorEvent.created_at >= prev_cutoff,
            BehaviorEvent.created_at < cutoff,
        )
    ) or 0

    # Insights from event_streams stream_trigger
    trigger_rows = (await db.execute(
        select(EventStreamRecord.stream_trigger, func.count())
        .where(
            EventStreamRecord.shop_name == shop,
            EventStreamRecord.created_at >= cutoff,
        )
        .group_by(EventStreamRecord.stream_trigger)
    )).all()

    insights = []
    for trigger, count in trigger_rows:
        if not trigger:
            continue
        pattern, description = TRIGGER_TO_INSIGHT.get(trigger, (trigger, trigger))
        insights.append(BehaviorInsightOut(pattern=pattern, count=count, description=description))

    return {
        "signals": BehaviorSignalOut(
            active_visitors=active_visitors,
            product_views=product_views,
            add_to_cart_count=add_to_cart_count,
            cart_abandoned=cart_abandoned,
            checkout_abandoned=checkout_abandoned,
            searches=searches,
            zero_result_searches=zero_result_searches,
            visitor_compare_rate=_compare_rate(active_visitors, prev_active_visitors),
            product_view_compare_rate=_compare_rate(product_views, prev_product_views),
            add_to_cart_compare_rate=_compare_rate(add_to_cart_count, prev_add_to_cart_count),
        ),
        "insights": insights,
    }


# ── AI Decisions ─────────────────────────────────────────────────

async def get_ai_decisions(
    db: AsyncSession,
    shop: str,
    days: int = 7,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    cutoff = _days_ago(days)
    offset = (page - 1) * page_size

    base_where = and_(
        EventStreamRecord.shop_name == shop,
        EventStreamRecord.created_at >= cutoff,
    )

    total = await db.scalar(
        select(func.count()).select_from(EventStreamRecord).where(base_where)
    ) or 0

    rows = (await db.execute(
        select(EventStreamRecord, ActionLogRecord)
        .outerjoin(ActionLogRecord, EventStreamRecord.action_id == ActionLogRecord.action_id)
        .where(base_where)
        .order_by(EventStreamRecord.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )).all()

    decisions = []
    for stream, action in rows:
        decision = AiDecisionOut(
            stream_id=stream.id,
            created_at=stream.created_at,
            stream_trigger=stream.stream_trigger,
            analysis_summary=stream.analysis_summary,
            skipped_reason=stream.skipped_reason,
            action=DecisionActionOut(
                action_id=action.action_id,
                action_type=action.action_type,
                action_content=_json_parse(action.action_content) or {},
                risk_level=action.risk_level,
                status=action.status,
            ) if action else None,
        )
        decisions.append(decision)

    return {
        "decisions": decisions,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


# ── Sales Value ──────────────────────────────────────────────────

async def get_sales_value(
    db: AsyncSession,
    shop: str,
    days: int = 7,
) -> dict:
    cutoff = _days_ago(days)

    # Action status counts
    status_rows = (await db.execute(
        select(ActionLogRecord.action_type, ActionLogRecord.status, func.count())
        .where(ActionLogRecord.shop_name == shop, ActionLogRecord.created_at >= cutoff)
        .group_by(ActionLogRecord.action_type, ActionLogRecord.status)
    )).all()

    emails_sent = 0
    site_messages_sent = 0
    pending_approval = 0
    approved = 0
    rejected = 0
    for action_type, status, count in status_rows:
        if action_type == "email" and status == "sent":
            emails_sent = count
        elif action_type == "site_message" and status == "sent":
            site_messages_sent = count
        elif status == "pending_approval":
            pending_approval += count
        elif status == "approved":
            approved += count
        elif status == "rejected":
            rejected += count

    total_actions = emails_sent + site_messages_sent + pending_approval + approved + rejected

    # Attributed revenue from action_feedback
    revenue_rows = (await db.execute(
        select(func.sum(ActionFeedback.detail))
        .where(
            ActionFeedback.shop == shop,
            ActionFeedback.feedback_type == "purchase_after_action",
            ActionFeedback.created_at >= cutoff,
        )
    )).scalar()
    attributed_revenue = float(revenue_rows) if revenue_rows else 0.0

    total_sent = emails_sent + site_messages_sent
    conversion_rate = (attributed_revenue / total_sent * 100) if total_sent > 0 else 0.0

    # Daily breakdown
    daily_rows = (await db.execute(
        select(
            func.date(ActionLogRecord.created_at).label("d"),
            func.sum(case((ActionLogRecord.action_type == "email", 1), else_=0)).label("emails"),
            func.sum(case((ActionLogRecord.action_type == "site_message", 1), else_=0)).label("site_messages"),
            func.sum(case((ActionLogRecord.status == "sent", 1), else_=0)).label("sent"),
            func.count().label("total"),
        )
        .where(ActionLogRecord.shop_name == shop, ActionLogRecord.created_at >= cutoff)
        .group_by(text("d"))
        .order_by(text("d"))
    )).all()

    daily_breakdown = [
        DailyActionOut(
            date=str(r.d),
            emails=int(r.emails or 0),
            site_messages=int(r.site_messages or 0),
            sent=int(r.sent or 0),
            converted=0,  # needs feedback join; placeholder
        )
        for r in daily_rows
    ]

    return {
        "summary": SalesValueOut(
            total_actions=total_actions,
            emails_sent=emails_sent,
            site_messages_sent=site_messages_sent,
            pending_approval=pending_approval,
            approved=approved,
            rejected=rejected,
            attributed_revenue=attributed_revenue,
            conversion_rate=round(conversion_rate, 2),
        ),
        "daily_breakdown": daily_breakdown,
    }


# ── Outreach Actions ─────────────────────────────────────────────

async def get_outreach_actions(
    db: AsyncSession,
    shop: str,
    days: int = 7,
    action_type: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    cutoff = _days_ago(days)
    offset = (page - 1) * page_size

    where = and_(ActionLogRecord.shop_name == shop, ActionLogRecord.created_at >= cutoff)
    if action_type:
        where = and_(where, ActionLogRecord.action_type == action_type)
    if status:
        where = and_(where, ActionLogRecord.status == status)

    total = await db.scalar(
        select(func.count()).select_from(ActionLogRecord).where(where)
    ) or 0

    rows = (await db.execute(
        select(ActionLogRecord)
        .where(where)
        .order_by(ActionLogRecord.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )).scalars().all()

    actions = [
        OutreachActionOut(
            action_id=r.action_id,
            action_type=r.action_type,
            action_content=_json_parse(r.action_content) or {},
            risk_level=r.risk_level,
            status=r.status,
            customer_email=r.customer_email,
            trigger_event_types=_json_parse(r.trigger_event_types) or [],
            created_at=r.created_at,
            approved_at=r.approved_at,
            sent_at=r.sent_at,
        )
        for r in rows
    ]

    return {
        "actions": actions,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


# ── Service Value ────────────────────────────────────────────────

async def _count_self_service_user_msgs(
    db: AsyncSession, shop: str, start: datetime, end: datetime | None,
) -> int:
    """Count role='user' messages in sessions that have no human_handoff in the window."""
    handoff_session_ids = (
        select(ChatMessage.session_id)
        .where(
            ChatMessage.shop_name == shop,
            ChatMessage.role == "human_handoff",
            ChatMessage.created_at >= start,
            *([ChatMessage.created_at < end] if end is not None else []),
        )
        .distinct()
    )
    return int((await db.execute(
        select(func.count())
        .where(
            ChatMessage.shop_name == shop,
            ChatMessage.role == "user",
            ChatMessage.created_at >= start,
            *([ChatMessage.created_at < end] if end is not None else []),
            ChatMessage.session_id.not_in(handoff_session_ids),
        )
    )).scalar_one() or 0)


async def get_service_value(
    db: AsyncSession,
    shop: str,
    days: int = 7,
) -> dict:
    cutoff = _days_ago(days)
    prev_cutoff = _days_ago(days * 2)

    # Session-level aggregates
    session_agg = (await db.execute(
        select(
            func.count(func.distinct(ChatMessage.session_id)).label("sessions"),
            func.count().label("messages"),
            func.sum(case((ChatMessage.role == "user", 1), else_=0)).label("user_msgs"),
            func.sum(case((ChatMessage.role == "human_handoff", 1), else_=0)).label("handoffs"),
            func.sum(case((ChatMessage.role == "tool_call", 1), else_=0)).label("tool_calls"),
        )
        .where(ChatMessage.shop_name == shop, ChatMessage.created_at >= cutoff)
    )).one()

    total_sessions = session_agg.sessions or 0
    total_messages = session_agg.messages or 0
    user_messages = int(session_agg.user_msgs or 0)
    handoffs = int(session_agg.handoffs or 0)
    tool_calls = int(session_agg.tool_calls or 0)
    ai_messages = total_messages - user_messages - handoffs

    self_service_user_msgs = await _count_self_service_user_msgs(db, shop, cutoff, None)
    self_service_rate = round(self_service_user_msgs / user_messages * 100, 1) if user_messages > 0 else 100.0

    # Previous-period aggregates for compare_rate (rolling window: [days*2, days) ago)
    prev_session_agg = (await db.execute(
        select(
            func.count(func.distinct(ChatMessage.session_id)).label("sessions"),
            func.count().label("messages"),
            func.sum(case((ChatMessage.role == "user", 1), else_=0)).label("user_msgs"),
            func.sum(case((ChatMessage.role == "human_handoff", 1), else_=0)).label("handoffs"),
        )
        .where(
            ChatMessage.shop_name == shop,
            ChatMessage.created_at >= prev_cutoff,
            ChatMessage.created_at < cutoff,
        )
    )).one()

    prev_total_sessions = prev_session_agg.sessions or 0
    prev_total_messages = prev_session_agg.messages or 0
    prev_user_messages = int(prev_session_agg.user_msgs or 0)
    prev_handoffs = int(prev_session_agg.handoffs or 0)
    prev_self_service_user_msgs = await _count_self_service_user_msgs(db, shop, prev_cutoff, cutoff)
    prev_self_service_rate = (
        round(prev_self_service_user_msgs / prev_user_messages * 100, 1) if prev_user_messages > 0 else 100.0
    )

    # Tool breakdown
    tool_rows = (await db.execute(
        select(ChatMessage.tool_name, func.count())
        .where(
            ChatMessage.shop_name == shop,
            ChatMessage.role == "tool_call",
            ChatMessage.created_at >= cutoff,
            ChatMessage.tool_name.isnot(None),
        )
        .group_by(ChatMessage.tool_name)
        .order_by(func.count().desc())
    )).all()

    tool_breakdown = [ToolUsageOut(tool_name=name, count=count) for name, count in tool_rows]

    # Daily breakdown
    daily_rows = (await db.execute(
        select(
            func.date(ChatMessage.created_at).label("d"),
            func.count(func.distinct(ChatMessage.session_id)).label("sessions"),
            func.count().label("messages"),
            func.sum(case((ChatMessage.role == "human_handoff", 1), else_=0)).label("handoffs"),
        )
        .where(ChatMessage.shop_name == shop, ChatMessage.created_at >= cutoff)
        .group_by(text("d"))
        .order_by(text("d"))
    )).all()

    daily_breakdown = [
        DailyServiceOut(
            date=str(r.d),
            sessions=int(r.sessions or 0),
            messages=int(r.messages or 0),
            handoffs=int(r.handoffs or 0),
        )
        for r in daily_rows
    ]

    return {
        "summary": ServiceValueOut(
            total_sessions=total_sessions,
            total_messages=total_messages,
            ai_messages=ai_messages,
            user_messages=user_messages,
            handoffs=handoffs,
            tool_calls=tool_calls,
            self_service_rate=self_service_rate,
            total_sessions_compare_rate=_compare_rate(total_sessions, prev_total_sessions),
            total_messages_compare_rate=_compare_rate(total_messages, prev_total_messages),
            handoffs_compare_rate=_compare_rate(handoffs, prev_handoffs),
            self_service_rate_compare_rate=(
                round((self_service_rate - prev_self_service_rate) / prev_self_service_rate * 100, 2)
                if prev_self_service_rate > 0 else 0.0
            ),
            compare_period="相比上周",
        ),
        "tool_breakdown": tool_breakdown,
        "daily_breakdown": daily_breakdown,
    }


# ── Product Cards Stats ──────────────────────────────────────────

async def get_product_cards_stats(
    db: AsyncSession,
    shop: str,
    days: int = 7,
) -> ProductCardsStatsResponse:
    cutoff = _days_ago(days)

    rows = (await db.execute(
        select(ChatMessage.content)
        .where(
            ChatMessage.shop_name == shop,
            ChatMessage.role == "product_cards",
            ChatMessage.created_at >= cutoff,
        )
    )).scalars().all()

    product_counts: dict[str, dict] = {}  # title -> {count, product_id}
    total = 0
    for content_str in rows:
        total += 1
        try:
            data = json.loads(content_str)
            products = data if isinstance(data, list) else data.get("products", [])
            if isinstance(products, list):
                for p in products:
                    title = p.get("title", p.get("product_title", "Unknown"))
                    pid = p.get("id", p.get("product_id"))
                    if title not in product_counts:
                        product_counts[title] = {"count": 0, "product_id": pid}
                    product_counts[title]["count"] += 1
        except (json.JSONDecodeError, TypeError):
            continue

    return ProductCardsStatsResponse(
        total_cards_shown=total,
        top_products=[
            TopProductOut(product_title=t, product_id=v.get("product_id"), count=v["count"])
            for t, v in sorted(product_counts.items(), key=lambda x: x[1]["count"], reverse=True)[:10]
        ],
    )


# ── Conversion Funnel ────────────────────────────────────────────

# (event_type, stage_name, stage_order). AI对话 uses ChatMessage table.
FUNNEL_STAGES: list[tuple[str, str, int]] = [
    ("page_view", "页面浏览", 1),
    ("ai_conversation", "AI对话", 2),
    ("product_view", "商品浏览", 3),
    ("add_to_cart", "加入购物车", 4),
    ("purchase", "支付确认", 5),
]


async def _count_distinct_behavior_sessions(
    db: AsyncSession, shop: str, event_type: str, cutoff: str
) -> int:
    return await db.scalar(
        select(func.count(func.distinct(BehaviorEvent.session_id)))
        .where(
            BehaviorEvent.shop == shop,
            BehaviorEvent.event_type == event_type,
            BehaviorEvent.created_at >= cutoff,
        )
    ) or 0


async def get_conversion_funnel(
    db: AsyncSession,
    shop: str,
    days: int = 7,
) -> dict:
    cutoff = _days_ago(days)

    counts: dict[str, int] = {}
    for event_type, _, _ in FUNNEL_STAGES:
        if event_type == "ai_conversation":
            counts[event_type] = await db.scalar(
                select(func.count(func.distinct(ChatMessage.session_id)))
                .where(
                    ChatMessage.shop_name == shop,
                    ChatMessage.created_at >= cutoff,
                )
            ) or 0
        else:
            counts[event_type] = await _count_distinct_behavior_sessions(db, shop, event_type, cutoff)

    stages: list[FunnelStageOut] = []
    prev_count: int | None = None
    for event_type, name, order in FUNNEL_STAGES:
        count = counts.get(event_type, 0)
        if prev_count is None:
            rate = 100.0
        elif prev_count > 0:
            rate = round(count / prev_count * 100, 2)
        else:
            rate = 0.0
        stages.append(FunnelStageOut(
            stage_name=name,
            stage_order=order,
            user_count=count,
            conversion_rate=rate,
        ))
        prev_count = count

    return {"stages": stages}


# ── Product Card Impressions (per customer) ──────────────────────

def _count_products_in_card(content_str: str | None) -> int:
    """Count products inside one product_cards message payload."""
    if not content_str:
        return 0
    try:
        data = json.loads(content_str)
    except (json.JSONDecodeError, TypeError):
        return 0
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        products = data.get("cards") or data.get("products") or []
        return len(products) if isinstance(products, list) else 0
    return 0


async def get_product_card_impressions(
    db: AsyncSession,
    shop: str,
    days: int = 7,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    cutoff = _days_ago(days)

    rows = (await db.execute(
        select(ChatMessage.session_id, ChatMessage.content, ChatMessage.created_at)
        .where(
            ChatMessage.shop_name == shop,
            ChatMessage.role == "product_cards",
            ChatMessage.created_at >= cutoff,
        )
        .order_by(ChatMessage.created_at.desc())
    )).all()

    # Aggregate per session_id. Rows are DESC by created_at, so the first
    # occurrence of a session_id carries its latest last_shown_at.
    agg: dict[str, dict] = {}
    for session_id, content_str, created_at in rows:
        if session_id not in agg:
            agg[session_id] = {"count": 0, "last_shown_at": created_at}
        agg[session_id]["count"] += _count_products_in_card(content_str)

    items = sorted(
        (
            {"customer_id": sid, "card_impression_count": v["count"], "last_shown_at": v["last_shown_at"]}
            for sid, v in agg.items()
        ),
        key=lambda x: x["last_shown_at"] or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )

    total = len(items)
    offset = (page - 1) * page_size
    page_items = items[offset:offset + page_size]

    return {
        "items": [ProductCardImpressionOut(**i) for i in page_items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }
