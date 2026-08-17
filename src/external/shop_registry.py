"""Shop Registry — loads Shopify credentials from MySQL shops table.

Caches credentials in memory with a configurable TTL to avoid hitting
MySQL on every tool call.  Thread-safe via asyncio.Lock.
"""
import logging
import time
from dataclasses import dataclass

import aiomysql

from src import config

logger = logging.getLogger(__name__)

_DEFAULT_TTL = 300  # 5 minutes


@dataclass
class ShopCredentials:
    shop_name: str
    domain: str           # e.g. "your-shop.myshopify.com"
    access_token: str
    storefront_token: str  # empty — not stored in shops table yet
    product_lang: str = "en"  # catalog language from shops.product_lang
    refresh_token: str | None = None
    expire_at: int | None = None


class ShopRegistry:
    """Async shop credential registry backed by MySQL."""

    def __init__(self, ttl: int = _DEFAULT_TTL) -> None:
        self._cache: dict[str, tuple[float, ShopCredentials]] = {}
        self._ttl = ttl
        self._pool: aiomysql.Pool | None = None
        self._lock = None  # created lazily (asyncio.Lock needs running loop)
        # None = not probed yet; True/False = refresh_token column exists
        self._has_refresh_token: bool | None = None

    def _get_lock(self):
        import asyncio
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    async def _ensure_pool(self) -> aiomysql.Pool:
        if self._pool is None or self._pool._closed:
            self._pool = await aiomysql.create_pool(
                host=config.MYSQL_HOST,
                port=config.MYSQL_PORT,
                user=config.MYSQL_USER,
                password=config.MYSQL_PASSWORD,
                db=config.MYSQL_DATABASE,
                autocommit=True,
                minsize=config.MYSQL_POOL_MIN_SIZE,
                maxsize=config.MYSQL_POOL_MAX_SIZE,
                connect_timeout=config.MYSQL_CONNECT_TIMEOUT,
                charset="utf8mb4",
            )
        return self._pool

    async def get_credentials(self, shop_name: str) -> ShopCredentials:
        """Return credentials for *shop_name*, querying MySQL on cache miss."""
        # Check cache
        entry = self._cache.get(shop_name)
        if entry and time.monotonic() - entry[0] < self._ttl:
            return entry[1]

        async with self._get_lock():
            # Double-check after acquiring lock
            entry = self._cache.get(shop_name)
            if entry and time.monotonic() - entry[0] < self._ttl:
                return entry[1]

            creds = await self._query_mysql(shop_name)
            self._cache[shop_name] = (time.monotonic(), creds)
            return creds

    async def _probe_refresh_token_column(self, conn) -> bool:
        """Detect whether shops.refresh_token exists.

        Prod (legacy Shopify app) lacks the column — tokens are permanent.
        Local (new Shopify app) has it — tokens are short-lived with refresh.
        Probed once per process and cached.
        """
        if self._has_refresh_token is not None:
            return self._has_refresh_token
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'shops' "
                "AND COLUMN_NAME = 'refresh_token' LIMIT 1",
                (config.MYSQL_DATABASE,),
            )
            row = await cur.fetchone()
        self._has_refresh_token = bool(row)
        logger.info(
            "[ShopRegistry] shops.refresh_token column present: %s",
            self._has_refresh_token,
        )
        return self._has_refresh_token

    async def _query_mysql(self, shop_name: str) -> ShopCredentials:
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            has_refresh = await self._probe_refresh_token_column(conn)
            cols = (
                "`name`, `domain`, `access_token`, `is_active`, "
                "`product_lang`, `expire_at`"
            )
            if has_refresh:
                cols += ", `refresh_token`"
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(
                    f"SELECT {cols} FROM shops WHERE `name` = %s LIMIT 1",
                    (shop_name,),
                )
                row = await cur.fetchone()

        if not row:
            raise ShopNotFoundError(f"Shop '{shop_name}' not found in registry")

        if not row.get("is_active"):
            logger.warning(
                "[ShopRegistry] Shop '%s' is inactive (is_active=0)", shop_name
            )

        domain = row["domain"] or ""
        # Shopify Admin API only works on *.myshopify.com domains.
        # If the stored domain is a custom domain, derive the myshopify domain from shop_name.
        if not domain.endswith(".myshopify.com"):
            domain = f"{shop_name}.myshopify.com"

        return ShopCredentials(
            shop_name=row["name"],
            domain=domain,
            access_token=row["access_token"],
            storefront_token="",
            product_lang=row.get("product_lang") or "en",
            refresh_token=row.get("refresh_token"),
            expire_at=row.get("expire_at"),
        )

    async def close(self) -> None:
        if self._pool and not self._pool._closed:
            self._pool.close()
            await self._pool.wait_closed()

    def invalidate(self, shop_name: str) -> None:
        """Clear cached credentials so next get_credentials() hits MySQL."""
        self._cache.pop(shop_name, None)


class ShopNotFoundError(Exception):
    """Raised when a shop_name is not found in the registry."""


# ── Module-level singleton ────────────────────────────────────────────────

_registry: ShopRegistry | None = None


def get_shop_registry() -> ShopRegistry:
    global _registry
    if _registry is None:
        _registry = ShopRegistry()
    return _registry
