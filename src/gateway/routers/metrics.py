"""Tracking + metrics routes — /events/track, /metrics/hourly, /metrics/stream, /pixel/activate."""
import asyncio
import json
import logging
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src import config
from src.gateway.database import get_db
from src.gateway.models.shop import Shop
from src.gateway.models.tracking import ActionFeedback
from src.gateway.schemas.tracking import (
    DashboardBucketOut,
    DashboardTotalsOut,
    EventTrackRequest,
    EventTrackResponse,
    FeedbackRequest,
    FeedbackResponse,
    MetricHourlyOut,
    MetricsDashboardResponse,
    MetricsHourlyResponse,
    PixelActivateRequest,
    PixelActivateResponse,
)
from src.gateway.services import metrics_broadcaster, metrics_service, tracking_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["tracking-metrics"])


def _normalize_shop_name(shop_name: str) -> str:
    """Strip .myshopify.com suffix so shop_name matches the value stored at ingestion."""
    if shop_name.endswith(".myshopify.com"):
        shop_name = shop_name.rsplit(".myshopify.com", 1)[0]
    return shop_name

# ── Shopify Admin GraphQL operations (ported from pixel.server.ts) ──

WEB_PIXELS_QUERY = """query WebPixels {
  webPixel {
    id
    settings
  }
}"""

WEB_PIXEL_CREATE = """mutation WebPixelCreate($webPixel: WebPixelInput!) {
  webPixelCreate(webPixel: $webPixel) {
    userErrors { code field message }
    webPixel { id settings }
  }
}"""

WEB_PIXEL_UPDATE = """mutation WebPixelUpdate($id: ID!, $webPixel: WebPixelInput!) {
  webPixelUpdate(id: $id, webPixel: $webPixel) {
    userErrors { code field message }
    webPixel { id settings }
  }
}"""


# ── Endpoints ─────────────────────────────────────────────────────────

@router.post("/events/track", response_model=EventTrackResponse)
async def track_event(request: Request, db: AsyncSession = Depends(get_db)):
    # Pixel sends JSON as text/plain to bypass CORS preflight.
    try:
        raw = await request.body()
        body = json.loads(raw)
    except (json.JSONDecodeError, Exception) as e:
        raise HTTPException(status_code=422, detail=f"Invalid JSON body: {e}")

    req = EventTrackRequest(**body)
    if req.shop.endswith(".myshopify.com"):
        req.shop = req.shop.removesuffix(".myshopify.com")
    result = await tracking_service.ingest_event(db, req)
    return EventTrackResponse(
        success=result["success"],
        event_id=result["event_id"],
        session_id=result["session_id"],
    )


@router.post("/events/feedback", response_model=FeedbackResponse)
async def record_feedback(req: FeedbackRequest, db: AsyncSession = Depends(get_db)):
    feedback = ActionFeedback(
        shop=req.shop_id,
        action_id=req.action_id,
        visitor_id=req.uid,
        session_id=req.session_id,
        feedback_type=req.feedback_type,
        detail=req.detail,
    )
    db.add(feedback)
    await db.commit()
    return FeedbackResponse(success=True)


@router.get("/metrics/hourly", response_model=MetricsHourlyResponse)
async def metrics_hourly(
    shop: str = Query(...),
    source: str | None = Query(None),
    days: int = Query(1, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
):
    try:
        from datetime import datetime, timedelta, timezone
        since = datetime.now(timezone.utc) - timedelta(days=days)
        rows = await metrics_service.query_hourly(
            db, _normalize_shop_name(shop), since=since, source=source, daily=days > 1,
        )
    except Exception as e:
        logger.error("[metrics_hourly] Query failed for shop=%s: %s", shop, e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    return MetricsHourlyResponse(
        rows=[
            MetricHourlyOut(
                hour_bucket=r.hour_bucket.isoformat(),
                event_type=r.event_type,
                count=r.count,
                sum_value=r.sum_value,
                currency=r.currency,
            )
            for r in rows
        ]
    )


@router.get("/metrics/dashboard", response_model=MetricsDashboardResponse)
async def metrics_dashboard(
    shop: str = Query(...),
    source: str | None = Query("pixel"),
    days: int = Query(1, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
):
    """Pre-aggregated dashboard: totals per event_type + per-bucket trend.

    Replaces client-side aggregation on the frontend. The frontend just
    renders ``totals`` and ``trend`` directly. Buckets are hourly when
    days==1, daily otherwise.
    """
    from datetime import datetime, timedelta, timezone

    normalized_shop = _normalize_shop_name(shop)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    daily = days > 1

    try:
        rows = await metrics_service.query_hourly(
            db, normalized_shop, since=since, source=source, daily=daily,
        )
        totals = await metrics_service.query_totals(
            db, normalized_shop, since=since, source=source,
        )
    except Exception as e:
        logger.error("[metrics_dashboard] Query failed for shop=%s: %s", shop, e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

    # Build a contiguous bucket axis so empty buckets show as zeros.
    now = datetime.now(timezone.utc)

    def label_for(d: datetime) -> str:
        return f"{d.month:02d}-{d.day:02d}" if daily else f"{d.hour:02d}:00"

    if daily:
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        axis = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
    else:
        hour = now.replace(minute=0, second=0, microsecond=0)
        axis = [hour - timedelta(hours=i) for i in range(23, -1, -1)]

    axis_index = {b.isoformat(): idx for idx, b in enumerate(axis)}
    trend: list[dict] = [{"label": label_for(b), "counts": {}} for b in axis]
    for r in rows:
        key = r.hour_bucket.isoformat() if isinstance(r.hour_bucket, datetime) else r.hour_bucket
        idx = axis_index.get(key)
        if idx is None:
            continue
        trend[idx]["counts"][r.event_type] = trend[idx]["counts"].get(r.event_type, 0) + r.count

    return MetricsDashboardResponse(
        shop=normalized_shop,
        days=days,
        totals={
            et: DashboardTotalsOut(count=v["count"], sum_value=v["sum_value"], currency=v["currency"])
            for et, v in totals.items()
        },
        trend=[DashboardBucketOut(label=b["label"], counts=b["counts"]) for b in trend],
    )


@router.get("/metrics/stream")
async def metrics_stream(shop: str = Query(...)):
    shop = _normalize_shop_name(shop)
    q = metrics_broadcaster.subscribe(shop)

    async def event_generator():
        yield f"data: {json.dumps({'type': 'hello', 'shop': shop, 'at': int(time.time() * 1000)})}\n\n"
        try:
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"data: {json.dumps({'type': 'metric', **event})}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            metrics_broadcaster.unsubscribe(shop, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/pixel/activate", response_model=PixelActivateResponse)
async def pixel_activate(
    req: PixelActivateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # Verify requesting shop matches JWT shop
    jwt_shop = getattr(request.state, "shop_name", None)
    if jwt_shop and jwt_shop != req.shop_name:
        raise HTTPException(status_code=403, detail="Shop name mismatch")

    # Look up shop access_token
    stmt = select(Shop).where(Shop.name == req.shop_name)
    result = await db.execute(stmt)
    shop = result.scalar_one_or_none()
    if not shop or not shop.access_token:
        return PixelActivateResponse(status="error", message="Shop not found or no access token")

    api_endpoint = req.app_url
    sales_agent_ws_url = config.AGENTS_URL.strip() or None
    desired_settings = json.dumps({
        "apiEndpoint": api_endpoint,
        **({"salesAgentWsUrl": sales_agent_ws_url} if sales_agent_ws_url else {}),
    })

    headers = {
        "X-Shopify-Access-Token": shop.access_token,
        "Content-Type": "application/json",
    }
    shop_domain = f"{req.shop_name}.myshopify.com"
    admin_url = f"https://{shop_domain}/admin/api/2024-01/graphql.json"

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            existing = await _fetch_existing_pixel(client, admin_url, headers)

            if not existing:
                variables = {"webPixel": {"settings": desired_settings}}
                resp = await client.post(
                    admin_url, headers=headers,
                    json={"query": WEB_PIXEL_CREATE, "variables": variables},
                )
                payload = resp.json()
                user_errors = _extract_user_errors(payload, "webPixelCreate")
                if user_errors:
                    return PixelActivateResponse(status="error", message="; ".join(user_errors))
                pixel_id = _get_nested(payload, "data", "webPixelCreate", "webPixel", "id") or ""
                return PixelActivateResponse(status="created", pixel_id=pixel_id, api_endpoint=api_endpoint)

            current_settings = _safe_parse_settings(
                _get_nested(payload if 'payload' in dir() else {}, "data", "webPixel", "settings") or existing.get("settings", "")
            )
            # Re-fetch for the case where we already had `existing`
            if isinstance(existing, dict):
                current_settings = _safe_parse_settings(existing.get("settings", ""))

            if current_settings.get("apiEndpoint") == api_endpoint and current_settings.get("salesAgentWsUrl") == sales_agent_ws_url:
                return PixelActivateResponse(status="unchanged", pixel_id=existing.get("id", ""), api_endpoint=api_endpoint)

            variables = {"id": existing.get("id"), "webPixel": {"settings": desired_settings}}
            resp = await client.post(
                admin_url, headers=headers,
                json={"query": WEB_PIXEL_UPDATE, "variables": variables},
            )
            payload = resp.json()
            user_errors = _extract_user_errors(payload, "webPixelUpdate")
            if user_errors:
                return PixelActivateResponse(status="error", message="; ".join(user_errors))
            pixel_id = _get_nested(payload, "data", "webPixelUpdate", "webPixel", "id") or existing.get("id", "")
            return PixelActivateResponse(status="updated", pixel_id=pixel_id, api_endpoint=api_endpoint)

    except Exception as e:
        logger.error("[pixel_activate] Error: %s", e)
        return PixelActivateResponse(status="error", message=str(e))


async def _fetch_existing_pixel(client: httpx.AsyncClient, admin_url: str, headers: dict) -> dict | None:
    try:
        resp = await client.post(
            admin_url, headers=headers,
            json={"query": WEB_PIXELS_QUERY},
        )
        payload = resp.json()
        messages = _extract_graphql_error_messages(payload.get("errors"))
        if any(_is_missing_pixel_error(m) for m in messages):
            return None
        if messages and not _get_nested(payload, "data", "webPixel"):
            raise Exception("; ".join(messages))
        pixel = _get_nested(payload, "data", "webPixel")
        return pixel
    except httpx.HTTPStatusError:
        raise
    except Exception as e:
        body = getattr(e, "body", None)
        messages = _extract_graphql_error_messages(getattr(body, "errors", None) if body else None)
        messages.append(str(e))
        if any(_is_missing_pixel_error(m) for m in messages):
            return None
        raise


def _extract_user_errors(payload: dict, mutation: str) -> list[str]:
    errors = _get_nested(payload, "data", mutation, "userErrors") or []
    return [e.get("message", "") for e in errors if e.get("message")]


def _extract_graphql_error_messages(errors) -> list[str]:
    out: list[str] = []
    if not errors:
        return out
    if isinstance(errors, str):
        out.append(errors)
    elif isinstance(errors, list):
        for e in errors:
            if isinstance(e, dict) and "message" in e:
                out.append(str(e["message"]))
            elif isinstance(e, str):
                out.append(e)
    elif isinstance(errors, dict):
        gq_errors = errors.get("graphQLErrors")
        if isinstance(gq_errors, list):
            for e in gq_errors:
                if isinstance(e, dict) and "message" in e:
                    out.append(str(e["message"]))
        if "message" in errors:
            out.append(str(errors["message"]))
    return [m for m in out if m]


def _is_missing_pixel_error(message: str | None) -> bool:
    if not message:
        return False
    return "no web pixel was found" in message.lower()


def _safe_parse_settings(raw: str) -> dict:
    try:
        return json.loads(raw) if raw else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _get_nested(obj, *keys, default=None):
    for k in keys:
        if not isinstance(obj, dict):
            return default
        obj = obj.get(k)
        if obj is None:
            return default
    return obj
