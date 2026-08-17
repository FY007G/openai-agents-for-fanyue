"""On-demand token refresh — called only on 401 from ShopifyClient.

Proactive token renewal is handled by the Gateway's background checker.
Agent side only triggers a refresh reactively when a 401 is received,
then updates the in-memory ShopifyClient with the new token.
"""
import asyncio
import logging
import time

import httpx

from src import config
from src.clients import update_shopify_client_token
from src.external.shop_registry import get_shop_registry

logger = logging.getLogger(__name__)


class TokenRefreshError(Exception):
    """Raised when token refresh fails."""

    def __init__(self, message: str, shop_name: str, is_permanent: bool = False):
        super().__init__(message)
        self.shop_name = shop_name
        self.is_permanent = is_permanent


class TokenRefreshManager:
    def __init__(self, failure_cooldown: int = 300) -> None:
        self._per_shop_locks: dict[str, asyncio.Lock] = {}
        self._last_failure: dict[str, float] = {}
        self._failure_cooldown = failure_cooldown

    def _get_lock(self, shop_name: str) -> asyncio.Lock:
        if shop_name not in self._per_shop_locks:
            self._per_shop_locks[shop_name] = asyncio.Lock()
        return self._per_shop_locks[shop_name]

    async def _call_gateway_refresh(self, shop_name: str) -> dict:
        """Call gateway's /api/auth/refresh endpoint.

        Returns the JSON response dict with at least {status, access_token, expire_at}.
        Raises TokenRefreshError on failure.
        """
        gateway_url = config.GATEWAY_URL
        shared_secret = config.GATEWAY_AGENT_SHARED_SECRET

        if not gateway_url or not shared_secret:
            raise TokenRefreshError(
                "GATEWAY_URL or GATEWAY_AGENT_SHARED_SECRET not configured",
                shop_name=shop_name,
                is_permanent=True,
            )

        url = f"{gateway_url}/api/auth/refresh"
        headers = {"X-Shared-Secret": shared_secret}
        payload = {"shop_name": shop_name}

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code == 200:
                    return resp.json()
                logger.warning(
                    "[TokenRefresh] Gateway refresh returned %d for shop=%s: %s",
                    resp.status_code, shop_name, resp.text[:300],
                )
        except Exception as e:
            logger.error("[TokenRefresh] Gateway refresh network error: %s", e)

        raise TokenRefreshError(
            f"Gateway refresh failed for shop '{shop_name}'",
            shop_name=shop_name,
            is_permanent=False,
        )

    async def _refresh_via_gateway(self, shop_name: str) -> None:
        """Call gateway refresh and update in-memory client.

        Must be called under per-shop lock.
        """
        # Invalidate cache so we read fresh credentials
        registry = get_shop_registry()
        registry.invalidate(shop_name)

        resp = await self._call_gateway_refresh(shop_name)
        status = resp.get("status", "error")

        if status == "need_oauth":
            raise TokenRefreshError(
                f"Shop '{shop_name}' needs re-authorization (refresh_token invalid)",
                shop_name=shop_name,
                is_permanent=True,
            )

        if status == "permanent":
            # Legacy permanent token (no refresh_token / expire_at == -1).
            # Gateway returns the stored access_token; sync in-memory client
            # with DB and treat as success — no refresh was performed.
            new_token = resp.get("access_token", "")
            if new_token:
                update_shopify_client_token(shop_name, new_token)
            registry.invalidate(shop_name)
            self._last_failure.pop(shop_name, None)
            logger.info(
                "[TokenRefresh] Shop=%s has permanent token, synced from DB (no refresh)",
                shop_name,
            )
            return

        if status != "ok":
            raise TokenRefreshError(
                f"Gateway returned status='{status}' for shop '{shop_name}'",
                shop_name=shop_name,
                is_permanent=False,
            )

        new_token = resp.get("access_token", "")
        if not new_token:
            raise TokenRefreshError(
                f"No access_token in gateway response for shop '{shop_name}'",
                shop_name=shop_name,
                is_permanent=False,
            )

        # Update in-memory client + clear registry cache
        update_shopify_client_token(shop_name, new_token)
        registry.invalidate(shop_name)
        self._last_failure.pop(shop_name, None)

        expire_at = resp.get("expire_at")
        logger.info(
            "[TokenRefresh] Successfully refreshed token via gateway for shop=%s, "
            "expire_at=%s",
            shop_name, expire_at,
        )

    async def handle_401(self, shop_name: str) -> None:
        """Handle a 401 error by refreshing the token via gateway.

        Called by ShopifyClient's _on_401 callback.
        Raises TokenRefreshError if refresh fails.
        """
        last_fail = self._last_failure.get(shop_name, 0)
        if time.monotonic() - last_fail < self._failure_cooldown:
            raise TokenRefreshError(
                f"Refresh cooldown active for shop '{shop_name}'",
                shop_name=shop_name,
                is_permanent=False,
            )

        lock = self._get_lock(shop_name)
        async with lock:
            try:
                await self._refresh_via_gateway(shop_name)
            except TokenRefreshError:
                self._last_failure[shop_name] = time.monotonic()
                raise


# ── Module-level singleton ─────────────────────────────────────────────

_manager: TokenRefreshManager | None = None


def get_token_refresh_manager() -> TokenRefreshManager:
    global _manager
    if _manager is None:
        _manager = TokenRefreshManager()
    return _manager
