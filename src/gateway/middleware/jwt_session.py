"""Shopify JWT session token middleware.

Verifies Shopify session tokens (App Bridge) using HS256 signature
with SHOPIFY_APP_SECRET. Falls back to unverified decode in dev mode
when the secret is not configured.

Standard flow:
  1. App Bridge provides session token (JWT) to frontend
  2. Frontend sends token in Authorization: Bearer header
  3. Middleware verifies signature + claims (exp, aud)
  4. Extracts shop name from verified payload → request.state.shop_name
"""
import logging

import jwt as pyjwt
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from src import config

logger = logging.getLogger(__name__)

WHITELIST_PATHS = {"/health", "/api/auth/begin", "/api/auth/uninstalled", "/api/auth/callback",
                   "/api/auth/authorize", "/api/auth/save-token", "/api/auth/refresh",
                   "/api/chat", "/api/chat/history",
                   "/api/chat/approve", "/api/chat/sync-cart", "/api/events/track",
                   "/api/chat/cart", "/api/chat/sessions", "/api/human-handoff"}
WHITELIST_PREFIXES = ("/docs", "/openapi.json", "/redoc", "/api/events/", "/api/metrics/", "/api/dashboard/",
                      "/api/chat/sessions/", "/api/bridge/")


def _verify_session_token(token: str) -> dict | None:
    """Verify Shopify session token and return payload, or None on failure."""
    secret = config.SHOPIFY_APP_SECRET

    if secret:
        try:
            payload = pyjwt.decode(
                token,
                secret,
                algorithms=["HS256"],
                audience=config.SHOPIFY_APP_API_KEY or None,
                options={"require": ["exp", "iss"], "leeway": 30},
            )
            iss = payload.get("iss", "")
            if not iss.startswith("https://") or "/admin" not in iss:
                logger.warning("[JWT] Invalid iss claim: %s", iss)
                return None
            return payload
        except pyjwt.ExpiredSignatureError:
            logger.warning("[JWT] Token expired")
            return None
        except pyjwt.InvalidAudienceError:
            logger.warning("[JWT] Invalid audience (aud != API_KEY)")
            return None
        except pyjwt.InvalidTokenError as e:
            logger.warning("[JWT] Token verification failed: %s", e)
            return None
    else:
        # Dev mode: no secret configured, decode without verification
        logger.debug("[JWT] No SHOPIFY_APP_SECRET configured — skipping signature verification")
        try:
            return pyjwt.decode(token, options={"verify_signature": False})
        except Exception:
            return None


def _shop_from_payload(payload: dict) -> str:
    """Extract shop name from a decoded JWT payload."""
    dest = payload.get("dest", "")
    shop_name = dest.replace("https://", "").replace("http://", "").split(".")[0]
    return shop_name


class JwtSessionMiddleware:
    """Pure ASGI middleware — compatible with StreamingResponse (SSE)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        path = request.url.path

        # Skip verification for whitelisted paths
        if path in WHITELIST_PATHS or any(path.startswith(p) for p in WHITELIST_PREFIXES):
            await self.app(scope, receive, send)
            return

        # Skip for non-API paths
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            logger.warning("[JWT] Missing Bearer token for %s", path)
            response = JSONResponse(status_code=401, content={"detail": "Missing Bearer token"})
            await response(scope, receive, send)
            return

        token = auth_header[7:]
        payload = _verify_session_token(token)
        if not payload:
            response = JSONResponse(status_code=401, content={"detail": "Invalid or expired token"})
            await response(scope, receive, send)
            return

        shop_name = _shop_from_payload(payload)
        if not shop_name:
            logger.warning("[JWT] Cannot extract shop from token for %s", path)
            response = JSONResponse(status_code=401, content={"detail": "Invalid token: missing shop"})
            await response(scope, receive, send)
            return

        request.state.shop_name = shop_name
        request.state.token_payload = payload
        await self.app(scope, receive, send)
