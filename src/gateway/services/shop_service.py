"""Shop service — upsert/deactivate shops, verify Shopify tokens."""
import logging
import time

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from src import config
from src.gateway.models.shop import Shop

logger = logging.getLogger(__name__)


async def get_active_shop(
    db: AsyncSession,
    shop_name: str,
    *,
    include_refresh_token: bool = False,
) -> Shop | None:
    stmt = select(Shop).where(
        Shop.name == shop_name, Shop.is_active.is_(True)
    ).limit(1)
    if include_refresh_token:
        # refresh_token is deferred; in async SQLAlchemy it cannot be
        # lazy-loaded (raises MissingGreenlet). Undefer explicitly when the
        # caller needs to read it.
        stmt = stmt.options(undefer(Shop.refresh_token))
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_active_shops_expiring_soon(db: AsyncSession, margin: int) -> list[Shop]:
    """Return active shops whose access token expires within margin seconds.

    ``refresh_token`` is declared ``deferred`` on the Shop model, so a plain
    ``select(Shop)`` does not load it. The token checker reads
    ``shop.refresh_token`` outside the query's await context, which would
    trigger an async lazy-load and raise ``MissingGreenlet``. Undefer the
    column here so it is loaded in the same round-trip.
    """
    now = int(time.time())
    cutoff = now + margin
    stmt = (
        select(Shop)
        .options(undefer(Shop.refresh_token))
        .where(
            Shop.is_active.is_(True),
            Shop.expire_at > 0,
            Shop.expire_at <= cutoff,
        )
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def upsert_shop(db: AsyncSession, **kwargs) -> Shop:
    """Insert or update a shop record."""
    shop_name = kwargs["name"]
    stmt = select(Shop).where(Shop.name == shop_name).limit(1)
    result = await db.execute(stmt)
    shop = result.scalar_one_or_none()

    now = int(time.time())
    if shop is None:
        kwargs.setdefault("expire_at", -1)
        shop = Shop(**kwargs, is_active=True, create_at=now, update_at=now)
        db.add(shop)
    else:
        for k, v in kwargs.items():
            setattr(shop, k, v)
        shop.is_active = True
        shop.update_at = now

    await db.commit()
    # Don't db.refresh(shop) — it would SELECT the deferred refresh_token
    # column, which doesn't exist on the legacy prod schema. Callers don't
    # use the returned shop; attribute access lazy-loads only the columns
    # that exist.
    return shop


async def deactivate_shop(db: AsyncSession, shop_name: str) -> bool:
    stmt = select(Shop).where(Shop.name == shop_name).limit(1)
    result = await db.execute(stmt)
    shop = result.scalar_one_or_none()
    if not shop:
        return False
    shop.is_active = False
    shop.update_at = int(time.time())
    await db.commit()
    return True


async def verify_access_token(shop_name: str, access_token: str) -> dict | None:
    """Call Shopify Shop API to verify the access token is still valid."""
    domain = f"{shop_name}.myshopify.com"
    url = f"https://{domain}/admin/api/2024-01/shop.json"
    headers = {"X-Shopify-Access-Token": access_token}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                return resp.json().get("shop", {})
    except Exception as e:
        logger.warning("[ShopService] Token verification failed: %s", e)
    return None


async def exchange_token(shop_name: str, session_token: str) -> dict | None:
    """Shopify Token Exchange Grant (RFC 8693).

    Exchange a session token from App Bridge for an expiring offline access token.
    Returns response dict with: access_token, scope, expires_in, refresh_token,
    refresh_token_expires_in.
    """
    domain = f"{shop_name}.myshopify.com"
    url = f"https://{domain}/admin/oauth/access_token"

    base_payload = {
        "client_id": config.SHOPIFY_APP_API_KEY,
        "client_secret": config.SHOPIFY_APP_SECRET,
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": session_token,
        "requested_token_type": "urn:shopify:params:oauth:token-type:offline-access-token",
        "expiring": 1,
    }

    token_types = [
        "urn:ietf:params:oauth:token-type:id_token",
        "urn:shopify:params:oauth:token-type:online-access-token",
    ]

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for tt in token_types:
                payload = {**base_payload, "subject_token_type": tt}
                resp = await client.post(url, json=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    token_val = data.get("access_token", "")
                    logger.info("[ShopService] Token exchange (%s) succeeded, token_prefix=%s len=%d scope=%s expires_in=%s",
                                tt, token_val[:10] if token_val else "EMPTY", len(token_val),
                                data.get("scope", ""), data.get("expires_in"))
                    return data
                logger.warning("[ShopService] Token exchange (%s) failed: %d body=%s",
                               tt, resp.status_code, resp.text[:500])
    except Exception as e:
        logger.error("[ShopService] Token exchange error: %s", e)
    return None


async def refresh_access_token(shop_name: str, refresh_token: str) -> dict | None:
    """Refresh an expiring offline access token using a refresh token.

    Uses the standard OAuth2 ``refresh_token`` grant (NOT the token-exchange
    variant — Shopify rejects ``subject_token_type=refresh_token`` with
    ``invalid_subject_token_type``).
    """
    domain = f"{shop_name}.myshopify.com"
    url = f"https://{domain}/admin/oauth/access_token"

    payload = {
        "client_id": config.SHOPIFY_APP_API_KEY,
        "client_secret": config.SHOPIFY_APP_SECRET,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                data = resp.json()
                logger.info("[ShopService] Token refresh succeeded, expires_in=%s", data.get("expires_in"))
                return data
            logger.warning("[ShopService] Token refresh failed: %d body=%s", resp.status_code, resp.text[:500])
    except Exception as e:
        logger.error("[ShopService] Token refresh error: %s", e)
    return None


async def register_products_webhook(shop_name: str, access_token: str) -> bool:
    """Register PRODUCTS_UPDATE webhook via Shopify GraphQL API."""
    callback_url = f"{config.GATEWAY_PUBLIC_URL}/webhooks/products_update"
    if not config.GATEWAY_PUBLIC_URL or callback_url.startswith("http://"):
        logger.info("[ShopService] Skipping webhook registration (GATEWAY_PUBLIC_URL not set or is http)")
        return True

    domain = f"{shop_name}.myshopify.com"
    url = f"https://{domain}/admin/api/2024-01/graphql.json"
    headers = {
        "X-Shopify-Access-Token": access_token,
        "Content-Type": "application/json",
    }
    query = {
        "query": """
        mutation {
          webhookSubscriptionCreate(
            topic: PRODUCTS_UPDATE
            webhookSubscription: { callbackUrl: "%s" }
          ) { webhookSubscription { id } userErrors { field message } }
        }
        """ % callback_url,
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=query, headers=headers)
            if resp.status_code == 200:
                body = resp.json()
                errors = body.get("data", {}).get("webhookSubscriptionCreate", {}).get("userErrors", [])
                if not errors:
                    return True
                # "already taken" means the webhook exists — treat as success
                if any("already been taken" in e.get("message", "") for e in errors):
                    logger.info("[ShopService] Webhook already registered, skipping")
                    return True
                logger.warning("[ShopService] Webhook creation errors: %s", errors)
    except Exception as e:
        logger.warning("[ShopService] Webhook registration error: %s", e)
    return False
