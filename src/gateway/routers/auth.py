"""Auth routes — Shopify OAuth and uninstall handling.

Standard flow:
  1. Frontend sends Shopify session token (from App Bridge) in Authorization header
  2. Backend verifies JWT, extracts shop name
  3. Exchange session token for expiring offline access token
  4. Save shop (access_token + refresh_token + expire_at) + register webhook → return OK
  5. If exchange fails → try refresh_token if available
  6. If refresh also fails → check stored token as fallback
  7. If all fail → return need_oauth so frontend redirects to /authorize
"""
import json
import logging
import time
import urllib.parse

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src import config
from src.gateway.database import get_db
from src.gateway.middleware.jwt_session import _verify_session_token, _shop_from_payload
from src.gateway.schemas.auth import (
    AuthBeginResponse,
    RefreshTokenRequest,
    RefreshTokenResponse,
    SaveTokenRequest,
    UninstallRequest,
)
from src.gateway.services import shop_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["auth"])


def _verify_shared_secret(request: Request) -> bool:
    """Verify the X-Shared-Secret header for inter-service auth."""
    secret = config.GATEWAY_AGENT_SHARED_SECRET
    if not secret:
        logger.warning("[auth] GATEWAY_AGENT_SHARED_SECRET not configured — rejecting refresh request")
        return False
    return request.headers.get("X-Shared-Secret", "") == secret


@router.post("/refresh", response_model=RefreshTokenResponse)
async def auth_refresh(req: RefreshTokenRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Refresh a shop's access token using the stored refresh_token.

    Called by the agent service when it detects a 401 or an expiring token.
    Uses shared-secret authentication (X-Shared-Secret header).
    """
    if not _verify_shared_secret(request):
        return RefreshTokenResponse(status="error", shop_name=req.shop_name)

    shop_name = req.shop_name
    shop = await shop_service.get_active_shop(db, shop_name, include_refresh_token=True)

    # 0. Permanent token (legacy Shopify app): no refresh_token, expire_at == -1.
    # Check expire_at first so we never lazy-load refresh_token on schemas
    # that lack the column (prod legacy shops table).
    if shop and shop.expire_at == -1:
        logger.info("[auth/refresh] shop=%s has permanent token (expire_at=-1), no refresh needed", shop_name)
        return RefreshTokenResponse(
            status="permanent", shop_name=shop_name,
            access_token=shop.access_token or "", expire_at=-1,
        )

    # 1. Try refresh_token
    if shop and shop.refresh_token:
        refresh_resp = await shop_service.refresh_access_token(shop_name, shop.refresh_token)
        if refresh_resp:
            access_token = refresh_resp.get("access_token", "")
            scope = refresh_resp.get("scope", "")
            if access_token:
                now = int(time.time())
                expires_in = refresh_resp.get("expires_in")
                expire_at = (now + expires_in) if expires_in else -1
                new_refresh_token = refresh_resp.get("refresh_token")
                await shop_service.upsert_shop(
                    db, name=shop_name, access_token=access_token,
                    scope=scope, refresh_token=new_refresh_token, expire_at=expire_at,
                )
                logger.info("[auth/refresh] token refresh succeeded for shop=%s", shop_name)
                return RefreshTokenResponse(
                    status="ok", shop_name=shop_name,
                    access_token=access_token, expire_at=expire_at,
                )

    # 2. Fallback: check if stored token is still valid
    if shop and shop.access_token:
        if shop.expire_at and shop.expire_at > 0 and shop.expire_at < int(time.time()):
            pass  # expired
        else:
            remote = await shop_service.verify_access_token(shop_name, shop.access_token)
            if remote:
                logger.info("[auth/refresh] stored token still valid for shop=%s", shop_name)
                return RefreshTokenResponse(
                    status="ok", shop_name=shop_name,
                    access_token=shop.access_token, expire_at=shop.expire_at,
                )

    logger.warning("[auth/refresh] no valid token for shop=%s, need_oauth", shop_name)
    return RefreshTokenResponse(status="need_oauth", shop_name=shop_name)


@router.post("/begin", response_model=AuthBeginResponse)
async def auth_begin(request: Request, db: AsyncSession = Depends(get_db)):
    """Shopify OAuth — exchange session token for expiring offline access token.

    Always attempts token exchange first to ensure we have a valid expiring
    offline access token (Shopify has deprecated non-expiring tokens).
    Falls back to refresh_token, then stored token if exchange fails.
    """
    try:
        session_token = request.headers.get("Authorization", "").replace("Bearer ", "")
        if not session_token:
            return AuthBeginResponse(status="error", shop_name="", is_new_install=False)

        # Verify JWT signature and claims
        payload = _verify_session_token(session_token)
        if not payload:
            return AuthBeginResponse(status="error", shop_name="", is_new_install=False)

        shop_name = _shop_from_payload(payload)
        if not shop_name:
            return AuthBeginResponse(status="error", shop_name="", is_new_install=False)

        shop = await shop_service.get_active_shop(db, shop_name, include_refresh_token=True)

        # 1. Always try token exchange first — ensures we get a fresh expiring token
        token_resp = await shop_service.exchange_token(shop_name, session_token)
        if token_resp:
            access_token = token_resp.get("access_token", "")
            scope = token_resp.get("scope", "")
            if access_token:
                logger.info("[auth/begin] token exchange succeeded for shop=%s", shop_name)
                return await _save_shop_and_respond(db, shop_name, shop, access_token, scope, token_resp)

        # 2. Try refresh_token if available (skip for permanent-token shops —
        # accessing shop.refresh_token lazy-loads a column that doesn't exist
        # on the legacy prod schema)
        if shop and shop.expire_at != -1 and shop.refresh_token:
            refresh_resp = await shop_service.refresh_access_token(shop_name, shop.refresh_token)
            if refresh_resp:
                access_token = refresh_resp.get("access_token", "")
                scope = refresh_resp.get("scope", "")
                if access_token:
                    logger.info("[auth/begin] token refresh succeeded for shop=%s", shop_name)
                    return await _save_shop_and_respond(db, shop_name, shop, access_token, scope, refresh_resp)

        # 3. Fallback: check if stored token is still valid
        if shop and shop.access_token:
            # Check if token hasn't expired (expire_at stores unix timestamp)
            if shop.expire_at and shop.expire_at > 0 and shop.expire_at < int(time.time()):
                logger.info("[auth/begin] stored token expired for shop=%s", shop_name)
            else:
                remote = await shop_service.verify_access_token(shop_name, shop.access_token)
                if remote and remote.get("domain") == (shop.domain or f"{shop_name}.myshopify.com"):
                    logger.info("[auth/begin] existing token valid for shop=%s (exchange+refresh failed)", shop_name)
                    return AuthBeginResponse(status="ok", shop_name=shop_name, is_new_install=False)

        # No valid token available — frontend needs to redirect to OAuth
        logger.warning("[auth/begin] no access token for shop=%s, need_oauth", shop_name)
        return AuthBeginResponse(status="need_oauth", shop_name=shop_name, is_new_install=False)
    except Exception:
        logger.exception("[auth/begin] unhandled error")
        return AuthBeginResponse(status="error", shop_name="", is_new_install=False)


async def _save_shop_and_respond(db, shop_name, shop, access_token, scope, token_resp: dict = None):
    """Save shop with access token and return success response."""
    shop_info = await shop_service.verify_access_token(shop_name, access_token)
    domain = shop_info.get("domain", f"{shop_name}.myshopify.com") if shop_info else f"{shop_name}.myshopify.com"
    email = shop_info.get("email", "") if shop_info else ""
    info_json = json.dumps(shop_info or {})
    is_new = shop is None or not shop.is_active

    # Calculate expire_at from expires_in
    now = int(time.time())
    expires_in = token_resp.get("expires_in") if token_resp else None
    expire_at = (now + expires_in) if expires_in else -1

    # Extract refresh_token
    refresh_token = token_resp.get("refresh_token") if token_resp else None

    await shop_service.upsert_shop(
        db, name=shop_name, domain=domain, email=email,
        info=info_json, access_token=access_token, scope=scope,
        refresh_token=refresh_token, expire_at=expire_at,
    )
    await shop_service.register_products_webhook(shop_name, access_token)
    return AuthBeginResponse(status="ok", shop_name=shop_name, is_new_install=is_new)


# ── Standard OAuth callback (authorization code flow) ────────────────

@router.get("/callback")
async def auth_callback(code: str, shop: str, db: AsyncSession = Depends(get_db)):
    """OAuth callback — exchange authorization code for expiring access token."""
    shop_name = shop.replace("https://", "").replace("http://", "")
    if shop_name.endswith(".myshopify.com"):
        shop_name = shop_name.rsplit(".myshopify.com", 1)[0]

    domain = f"{shop_name}.myshopify.com"
    url = f"https://{domain}/admin/oauth/access_token"
    payload = {
        "client_id": config.SHOPIFY_APP_API_KEY,
        "client_secret": config.SHOPIFY_APP_SECRET,
        "code": code,
        "expiring": 1,
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, data=payload)
        if resp.status_code != 200:
            logger.error("[auth/callback] token exchange failed: %d %s", resp.status_code, resp.text[:300])
            return {"status": "error", "message": "Token exchange failed"}

    data = resp.json()
    access_token = data.get("access_token", "")
    scope = data.get("scope", "")

    if not access_token:
        return {"status": "error", "message": "No access token in response"}

    existing = await shop_service.get_active_shop(db, shop_name)
    await _save_shop_and_respond(db, shop_name, existing, access_token, scope, data)
    logger.info("[auth/callback] shop=%s saved successfully", shop_name)

    # Redirect back to the app
    app_url = config.GATEWAY_PUBLIC_URL or "https://app.example.com"
    return RedirectResponse(url=f"{app_url}?shop={shop_name}.myshopify.com&auth=success")


@router.get("/authorize")
async def auth_authorize(shop: str):
    """Redirect to Shopify's OAuth authorize endpoint."""
    shop_name = shop.replace("https://", "").replace("http://", "")
    if not shop_name.endswith(".myshopify.com"):
        shop_name = f"{shop_name}.myshopify.com"

    redirect_uri = f"{config.GATEWAY_PUBLIC_URL or 'https://app.example.com'}/api/auth/callback"
    params = urllib.parse.urlencode({
        "client_id": config.SHOPIFY_APP_API_KEY,
        "scope": config.SHOPIFY_APP_SCOPES,
        "redirect_uri": redirect_uri,
        "response_type": "code",
    })
    authorize_url = f"https://{shop_name}/admin/oauth/authorize?{params}"
    return RedirectResponse(url=authorize_url)


@router.post("/save-token")
async def auth_save_token(req: SaveTokenRequest, db: AsyncSession = Depends(get_db)):
    """Save an access token obtained via OAuth callback."""
    shop = await shop_service.get_active_shop(db, req.shop_name)
    shop_info = await shop_service.verify_access_token(req.shop_name, req.access_token)
    domain = shop_info.get("domain", f"{req.shop_name}.myshopify.com") if shop_info else f"{req.shop_name}.myshopify.com"
    email = shop_info.get("email", "") if shop_info else ""
    info_json = json.dumps(shop_info or {})

    await shop_service.upsert_shop(
        db, name=req.shop_name, domain=domain, email=email,
        info=info_json, access_token=req.access_token, scope=req.scope,
    )
    await shop_service.register_products_webhook(req.shop_name, req.access_token)
    logger.info("[auth/save-token] shop=%s saved", req.shop_name)
    return {"status": "ok"}


@router.post("/uninstalled")
async def auth_uninstalled(req: UninstallRequest, db: AsyncSession = Depends(get_db)):
    """Mark shop as inactive on uninstall."""
    shop_name = req.shop_name
    shop_name = shop_name.replace("https://", "").replace("http://", "")
    if shop_name.endswith(".myshopify.com"):
        shop_name = shop_name.rsplit(".myshopify.com", 1)[0]

    deactivated = await shop_service.deactivate_shop(db, shop_name)
    if not deactivated:
        logger.warning("[Auth] Shop '%s' not found for deactivation", shop_name)
    return {"status": "ok"}
