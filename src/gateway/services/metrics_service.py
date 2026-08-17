"""Metrics aggregation service — upsert + query for metrics_hourly table."""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.models.tracking import MetricHourly

logger = logging.getLogger(__name__)


@dataclass
class MetricBucket:
    """Aggregated metric row — hour_bucket is either an hour or a day (00:00:00)."""
    hour_bucket: datetime
    event_type: str
    count: int
    sum_value: float
    currency: str


def _hour_bucket(dt: datetime) -> datetime:
    d = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return d.replace(minute=0, second=0, microsecond=0)


async def upsert_metric(
    db: AsyncSession,
    shop: str,
    event_type: str,
    value: float | None,
    currency: str | None,
    occurred_at: datetime | None = None,
    source: str = "pixel",
    auto_commit: bool = True,
) -> None:
    occurred_at = occurred_at or datetime.now(timezone.utc)
    bucket = _hour_bucket(occurred_at)
    currency_key = currency or ""
    delta = value if value is not None and isinstance(value, (int, float)) else 0

    stmt = mysql_insert(MetricHourly).values(
        id=str(uuid.uuid4()),
        shop=shop,
        hour_bucket=bucket,
        event_type=event_type,
        currency=currency_key,
        source=source,
        count=1,
        sum_value=delta,
    )
    stmt = stmt.on_duplicate_key_update(
        count=MetricHourly.count + 1,
        sum_value=MetricHourly.sum_value + delta,
        updated_at=datetime.now(timezone.utc),
    )
    await db.execute(stmt)
    if auto_commit:
        await db.commit()


async def query_hourly(
    db: AsyncSession,
    shop: str,
    since: datetime | None = None,
    source: str | None = None,
    daily: bool = False,
) -> list[MetricBucket]:
    if since is None:
        from datetime import timedelta
        since = datetime.now(timezone.utc) - timedelta(hours=24)

    if daily:
        # Aggregate by calendar day to reduce payload for multi-day ranges.
        day_expr = func.date(MetricHourly.hour_bucket)
        stmt = (
            select(
                day_expr.label("hour_bucket"),
                MetricHourly.event_type,
                func.sum(MetricHourly.count).label("count"),
                func.sum(MetricHourly.sum_value).label("sum_value"),
                MetricHourly.currency,
            )
            .where(MetricHourly.shop == shop, MetricHourly.hour_bucket >= since)
            .group_by(
                day_expr,
                MetricHourly.event_type,
                MetricHourly.currency,
            )
            .order_by(day_expr.asc())
        )
        if source is not None:
            stmt = stmt.where(MetricHourly.source == source)
        result = await db.execute(stmt)
        rows: list[MetricBucket] = []
        for r in result.all():
            day_val = r.hour_bucket
            if isinstance(day_val, str):
                day = datetime.strptime(day_val, "%Y-%m-%d")
            elif isinstance(day_val, datetime):
                day = day_val
            else:
                # date object (not datetime) — normalize to datetime at midnight
                day = datetime(day_val.year, day_val.month, day_val.day)
            rows.append(MetricBucket(
                hour_bucket=day,
                event_type=r.event_type,
                count=int(r.count or 0),
                sum_value=float(r.sum_value or 0),
                currency=r.currency or "",
            ))
        return rows

    stmt = (
        select(MetricHourly)
        .where(MetricHourly.shop == shop, MetricHourly.hour_bucket >= since)
    )
    if source is not None:
        stmt = stmt.where(MetricHourly.source == source)
    stmt = stmt.order_by(MetricHourly.hour_bucket.asc())
    result = await db.execute(stmt)
    return [
        MetricBucket(
            hour_bucket=r.hour_bucket,
            event_type=r.event_type,
            count=r.count,
            sum_value=r.sum_value,
            currency=r.currency or "",
        )
        for r in result.scalars().all()
    ]


async def query_totals(
    db: AsyncSession,
    shop: str,
    since: datetime | None = None,
    source: str | None = None,
) -> dict[str, dict]:
    """Aggregate totals per event_type over a window.

    Returns ``{event_type: {"count": int, "sum_value": float, "currency": str}}``.
    Currency is taken from the first row seen per event_type (events within
    a type typically share a currency).
    """
    if since is None:
        from datetime import timedelta
        since = datetime.now(timezone.utc) - timedelta(hours=24)

    stmt = (
        select(
            MetricHourly.event_type,
            func.sum(MetricHourly.count).label("count"),
            func.sum(MetricHourly.sum_value).label("sum_value"),
            MetricHourly.currency,
        )
        .where(MetricHourly.shop == shop, MetricHourly.hour_bucket >= since)
        .group_by(MetricHourly.event_type, MetricHourly.currency)
        .order_by(MetricHourly.event_type)
    )
    if source is not None:
        stmt = stmt.where(MetricHourly.source == source)
    result = await db.execute(stmt)
    totals: dict[str, dict] = {}
    for r in result.all():
        et = r.event_type
        cur = r.currency or ""
        if et in totals:
            totals[et]["count"] += int(r.count or 0)
            totals[et]["sum_value"] += float(r.sum_value or 0)
        else:
            totals[et] = {
                "count": int(r.count or 0),
                "sum_value": float(r.sum_value or 0),
                "currency": cur,
            }
    return totals
