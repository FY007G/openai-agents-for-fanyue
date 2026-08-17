"""Shopify Admin API Client — async REST + GraphQL calls via aiohttp.

References the Go implementation at chatbot-api/internal/graphql_shopify/.
Uses Shopify API version 2025-01, matching the Go client.
"""
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable

import aiohttp
from babel.numbers import get_currency_symbol

logger = logging.getLogger(__name__)

_CONNECTOR_ERRORS = (aiohttp.ClientConnectorError, aiohttp.ClientSSLError, asyncio.TimeoutError)
_MAX_RETRIES = 2

API_VERSION = "2025-01"


def _currency_code_to_symbol(code: str | None) -> str:
    """Convert an ISO 4217 currency code to its symbol (e.g. EUR -> €, USD -> $).

    Returns the original code on missing/unknown input so downstream never breaks.
    """
    if not code:
        return "USD"
    try:
        return get_currency_symbol(code) or code
    except Exception:
        return code


def _price_to_float(value: Any) -> float | None:
    """Coerce a Shopify GraphQL price string to float.

    Returns None for empty/non-numeric input so callers can distinguish "no price"
    from "free". Mirrors the float type returned by the Elasticsearch backend.
    """
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


_WEIGHT_UNIT_MAP = {
    "GRAMS": "g",
    "KILOGRAMS": "kg",
    "OUNCES": "oz",
    "POUNDS": "lb",
}


def _normalize_weight_unit(value: Any) -> str:
    """Map Shopify WeightUnit enum (GRAMS/KILOGRAMS/OUNCES/POUNDS) to short form."""
    if not value:
        return "kg"
    return _WEIGHT_UNIT_MAP.get(str(value).upper(), str(value).lower())


class ShopifyClient:
    """Async Shopify Admin API client (REST + GraphQL) + Storefront Cart API."""

    def __init__(
        self,
        shop_domain: str,
        access_token: str,
        api_version: str = API_VERSION,
        timeout: int = 15,
        storefront_access_token: str = "",
        _on_401: Callable[[], Awaitable] | None = None,
    ):
        self.shop_domain = shop_domain
        self.access_token = access_token
        self.api_version = api_version
        self.timeout = timeout
        self.storefront_access_token = storefront_access_token
        self._on_401 = _on_401
        self._base_url = f"https://{shop_domain}/admin/api/{api_version}"
        self._graphql_url = f"https://{shop_domain}/admin/api/{api_version}/graphql.json"
        self._storefront_url = f"https://{shop_domain}/api/{api_version}/graphql.json"
        self._headers = {
            "X-Shopify-Access-Token": access_token,
            "Content-Type": "application/json",
        }
        self._storefront_headers = {
            "Content-Type": "application/json",
        }
        if storefront_access_token:
            self._storefront_headers["X-Shopify-Storefront-Access-Token"] = storefront_access_token

        # Per-shop LRU cache for shipping/tax data. Shop is single-tenant per
        # instance, so keys don't need a shop dimension. Pre-initialize 3 locks
        # for the 3 positive-cache keys — markets_negative is written inside the
        # markets factory (under the markets lock), so no separate lock needed.
        self._cache: dict[str, tuple[float, Any]] = {}
        self._cache_locks: dict[str, asyncio.Lock] = {
            "shipping_zones": asyncio.Lock(),
            "shop_tax_inclusion": asyncio.Lock(),
            "markets": asyncio.Lock(),
            "delivery_profile": asyncio.Lock(),
        }

    def update_access_token(self, new_token: str) -> None:
        """Replace the access token used for API calls."""
        self.access_token = new_token
        self._headers["X-Shopify-Access-Token"] = new_token

    async def _get(self, path: str, params: dict | None = None) -> dict:
        """REST GET request, with retry on transient connection errors and 401 token refresh."""
        url = f"{self._base_url}{path}"
        last_err = None
        _refresh_attempted = False
        for attempt in range(_MAX_RETRIES + 1):
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout)) as session:
                    async with session.get(url, headers=self._headers, params=params) as resp:
                        body = await resp.json()
                        if resp.status == 401 and self._on_401 is not None and not _refresh_attempted:
                            _refresh_attempted = True
                            try:
                                await self._on_401()
                                continue
                            except Exception as refresh_err:
                                logger.error("[ShopifyClient] 401 refresh failed: %s", refresh_err)
                        if resp.status != 200:
                            logger.error(
                                "[ShopifyClient] GET %s failed: status=%s, body=%s",
                                path, resp.status, str(body)[:500],
                            )
                            raise ShopifyAPIError(
                                f"Shopify API error {resp.status}: {str(body)[:200]}",
                                status_code=resp.status,
                            )
                        return body
            except _CONNECTOR_ERRORS as e:
                last_err = e
                if attempt < _MAX_RETRIES:
                    wait = 0.5 * (2 ** attempt)
                    logger.warning("[ShopifyClient] GET %s connection error (attempt %d/%d): %s — retrying in %.1fs",
                                   path, attempt + 1, _MAX_RETRIES + 1, e, wait)
                    await asyncio.sleep(wait)
                else:
                    raise
        raise last_err

    async def _post(self, path: str, json_body: dict) -> dict:
        """REST POST request, with retry on transient connection errors and 401 token refresh."""
        url = f"{self._base_url}{path}"
        last_err = None
        _refresh_attempted = False
        for attempt in range(_MAX_RETRIES + 1):
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout)) as session:
                    async with session.post(url, headers=self._headers, json=json_body) as resp:
                        body = await resp.json()
                        if resp.status == 401 and self._on_401 is not None and not _refresh_attempted:
                            _refresh_attempted = True
                            try:
                                await self._on_401()
                                continue
                            except Exception as refresh_err:
                                logger.error("[ShopifyClient] 401 refresh failed: %s", refresh_err)
                        if resp.status not in (200, 201):
                            logger.error(
                                "[ShopifyClient] POST %s failed: status=%s, body=%s",
                                path, resp.status, str(body)[:500],
                            )
                            raise ShopifyAPIError(
                                f"Shopify API error {resp.status}: {str(body)[:200]}",
                                status_code=resp.status,
                            )
                        return body
            except _CONNECTOR_ERRORS as e:
                last_err = e
                if attempt < _MAX_RETRIES:
                    wait = 0.5 * (2 ** attempt)
                    logger.warning("[ShopifyClient] POST %s connection error (attempt %d/%d): %s — retrying in %.1fs",
                                   path, attempt + 1, _MAX_RETRIES + 1, e, wait)
                    await asyncio.sleep(wait)
                else:
                    raise
        raise last_err

    async def _graphql_query(self, query: str, variables: dict | None = None) -> dict:
        """GraphQL query via POST, with retry on transient connection errors and 401 token refresh."""
        payload = {"query": query}
        if variables:
            payload["variables"] = variables
        last_err = None
        _refresh_attempted = False
        for attempt in range(_MAX_RETRIES + 1):
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout)) as session:
                    async with session.post(self._graphql_url, headers=self._headers, json=payload) as resp:
                        body = await resp.json()
                        if resp.status == 401 and self._on_401 is not None and not _refresh_attempted:
                            _refresh_attempted = True
                            try:
                                await self._on_401()
                                continue
                            except Exception as refresh_err:
                                logger.error("[ShopifyClient] 401 refresh failed: %s", refresh_err)
                        if resp.status != 200:
                            raise ShopifyAPIError(
                                f"Shopify GraphQL error {resp.status}: {str(body)[:200]}",
                                status_code=resp.status,
                            )
                        if "errors" in body:
                            logger.warning(f"[ShopifyClient] GraphQL errors: {body['errors']}")
                            # Detect protected-customer-data access denial so callers
                            # (e.g. order_query) can surface the friendly instructions
                            # instead of treating it as "no orders found".
                            for err in body["errors"]:
                                code = (err.get("extensions") or {}).get("code") or ""
                                msg = (err.get("message") or "").lower()
                                if code == "ACCESS_DENIED" or "protected customer data" in msg:
                                    raise ShopifyAPIError(
                                        f"Protected customer data access not approved: {str(err)[:200]}",
                                        status_code=403,
                                    )
                        return body.get("data", {})
            except _CONNECTOR_ERRORS as e:
                last_err = e
                if attempt < _MAX_RETRIES:
                    wait = 0.5 * (2 ** attempt)
                    logger.warning("[ShopifyClient] GraphQL connection error (attempt %d/%d): %s — retrying in %.1fs",
                                   attempt + 1, _MAX_RETRIES + 1, e, wait)
                    await asyncio.sleep(wait)
                else:
                    raise
        raise last_err  # unreachable, but satisfies type checker

    # ── Order ─────────────────────────────────────────────────────────────

    async def get_order(self, order_id: str) -> dict:
        """Get a single order by ID (REST).

        Args:
            order_id: Shopify order ID (numeric or GID). If numeric, uses REST path.

        Returns:
            {"order": {...}}
        """
        # Extract numeric ID from GID if needed
        numeric_id = _extract_numeric_id(order_id)
        return await self._get(f"/orders/{numeric_id}.json")

    async def list_orders(self, email: str | None = None, limit: int = 10, status: str = "any") -> dict:
        """List orders, optionally filtered by email (GraphQL Admin API).

        GraphQL `orders(query:)` supports `email:foo@bar.com` natively, unlike
        the REST endpoint which silently ignores an `email` query param.

        Returns:
            {"orders": [{name, order_number, id, email, financial_status,
                         fulfillment_status, total_price, currency, created_at,
                         line_items: [{title, quantity, price}]}, ...]}
        """
        # GraphQL caps `first` at 250 per page.
        first = max(1, min(int(limit), 250))

        query = """
        query ListOrders($first: Int!, $query: String) {
            orders(first: $first, query: $query, sortKey: CREATED_AT, reverse: true) {
                edges {
                    node {
                        id
                        name
                        number
                        email
                        createdAt
                        displayFinancialStatus
                        displayFulfillmentStatus
                        totalPriceSet { shopMoney { amount currencyCode } }
                        lineItems(first: 10) {
                            edges {
                                node {
                                    title
                                    quantity
                                    originalUnitPriceSet { shopMoney { amount } }
                                }
                            }
                        }
                    }
                }
            }
        }
        """

        # Build search query: email filter + optional status filter.
        parts: list[str] = []
        if email:
            parts.append(f"email:{email}")
        if status and status != "any":
            parts.append(f"status:{status}")
        variables: dict[str, Any] = {"first": first}
        if parts:
            variables["query"] = " ".join(parts)

        data = await self._graphql_query(query, variables)

        orders: list[dict[str, Any]] = []
        orders_data = (data or {}).get("orders") or {}
        for edge in orders_data.get("edges", []):
            node = edge.get("node", {}) or {}
            line_items: list[dict[str, Any]] = []
            for li_edge in (node.get("lineItems") or {}).get("edges", []):
                li = li_edge.get("node", {}) or {}
                li_price_set = li.get("originalUnitPriceSet") or {}
                line_items.append({
                    "title": li.get("title", "Unknown"),
                    "quantity": li.get("quantity", 0),
                    "price": (li_price_set.get("shopMoney") or {}).get("amount", "?"),
                })
            price_set = node.get("totalPriceSet") or {}
            shop_money = price_set.get("shopMoney") or {}
            orders.append({
                "id": node.get("id", ""),
                "name": node.get("name", ""),
                "order_number": node.get("number"),
                "email": node.get("email", ""),
                "financial_status": node.get("displayFinancialStatus", "unknown"),
                "fulfillment_status": node.get("displayFulfillmentStatus", "unfulfilled"),
                "total_price": shop_money.get("amount", "?"),
                "currency": shop_money.get("currencyCode", "USD"),
                "created_at": node.get("createdAt", ""),
                "line_items": line_items,
            })

        return {"orders": orders}

    # ── Fulfillment / Logistics ────────────────────────────────────────────

    async def get_fulfillments(self, order_id: str) -> dict:
        """Get fulfillments for an order (REST).

        Returns:
            {"fulfillments": [...]}
        """
        numeric_id = _extract_numeric_id(order_id)
        return await self._get(f"/orders/{numeric_id}/fulfillments.json")

    # ── Refund / Return ────────────────────────────────────────────────────

    async def get_refunds(self, order_id: str) -> dict:
        """Get refunds for an order (REST).

        Returns:
            {"refunds": [...]}
        """
        numeric_id = _extract_numeric_id(order_id)
        return await self._get(f"/orders/{numeric_id}/refunds.json")

    async def create_refund(
        self,
        order_id: str,
        refund_line_items: list[dict],
        shipping: dict | None = None,
        note: str | None = None,
    ) -> dict:
        """Create a refund (REST POST).

        Args:
            order_id: Shopify order ID
            refund_line_items: [{"line_item_id": int, "quantity": int, "restock_type": "return"}]
            shipping: {"full_refund": True} or {"amount": "0.00"}
            note: Optional note

        Returns:
            {"refund": {...}}
        """
        numeric_id = _extract_numeric_id(order_id)
        body: dict[str, Any] = {
            "refund": {
                "refund_line_items": refund_line_items,
            }
        }
        if shipping:
            body["refund"]["shipping"] = shipping
        if note:
            body["refund"]["note"] = note
        return await self._post(f"/orders/{numeric_id}/refunds.json", body)

    # ── Policies ───────────────────────────────────────────────────────────

    async def get_policies(self) -> dict:
        """Get shop policies (REST).

        Returns:
            {"policies": [{title, body, url, handle}, ...]}
        """
        return await self._get("/policies.json")

    # ── Storefront Cart API ────────────────────────────────────────────────

    async def _storefront_graphql_query(self, query: str, variables: dict | None = None) -> dict:
        """Execute a GraphQL query against the Storefront API."""
        payload: dict[str, Any] = {"query": query}
        if variables:
            payload["variables"] = variables
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout)) as session:
            async with session.post(
                self._storefront_url, headers=self._storefront_headers, json=payload
            ) as resp:
                body = await resp.json()
                if resp.status != 200:
                    raise ShopifyAPIError(f"Storefront API error {resp.status}: {str(body)[:200]}")
                if "errors" in body:
                    logger.warning(f"[ShopifyClient] Storefront GraphQL errors: {body['errors']}")
                return body.get("data", {})

    async def cart_create(self, merchandise_id: str, quantity: int = 1) -> dict:
        """Create a new Storefront cart with one line item.

        Args:
            merchandise_id: Product variant ID (Shopify GID, e.g. gid://shopify/ProductVariant/123)
            quantity: Quantity to add (default 1)

        Returns:
            {"cart_id": str, "checkout_url": str}
        """
        query = """
        mutation cartCreate($input: CartInput!) {
            cartCreate(input: $input) {
                cart {
                    id
                    checkoutUrl
                    totalQuantity
                    lines(first: 10) {
                        edges {
                            node {
                                id
                                quantity
                                merchandise {
                                    ... on ProductVariant {
                                        id
                                        title
                                        priceV2 { amount currencyCode }
                                    }
                                }
                            }
                        }
                    }
                }
                userErrors { field message }
            }
        }
        """
        variables = {
            "input": {
                "lines": [{"merchandiseId": merchandise_id, "quantity": quantity}],
            }
        }
        data = await self._storefront_graphql_query(query, variables)
        result = data.get("cartCreate", {})
        errors = result.get("userErrors", [])
        if errors:
            msgs = "; ".join(f"{e.get('field', '')}: {e.get('message', '')}" for e in errors)
            raise ShopifyAPIError(f"cartCreate failed: {msgs}")

        cart = result.get("cart", {})
        lines = []
        for edge in cart.get("lines", {}).get("edges", []):
            node = edge.get("node", {})
            merch = node.get("merchandise", {})
            price = merch.get("priceV2", {})
            lines.append({
                "line_id": node.get("id", ""),
                "quantity": node.get("quantity", 0),
                "variant_id": merch.get("id", ""),
                "variant_title": merch.get("title", ""),
                "price": price.get("amount", "?"),
                "currency": price.get("currencyCode", "USD"),
            })

        return {
            "cart_id": cart.get("id", ""),
            "checkout_url": cart.get("checkoutUrl", ""),
            "total_quantity": cart.get("totalQuantity", 0),
            "lines": lines,
        }

    async def cart_lines_add(self, cart_id: str, merchandise_id: str, quantity: int = 1) -> dict:
        """Add a line item to an existing Storefront cart.

        Args:
            cart_id: Storefront Cart ID (gid://shopify/Cart/...)
            merchandise_id: Product variant ID
            quantity: Quantity to add (default 1)

        Returns:
            {"cart_id": str, "checkout_url": str, "total_quantity": int, "lines": [...]}
        """
        query = """
        mutation cartLinesAdd($cartId: ID!, $lines: [CartLineInput!]!) {
            cartLinesAdd(cartId: $cartId, lines: $lines) {
                cart {
                    id
                    checkoutUrl
                    totalQuantity
                    lines(first: 10) {
                        edges {
                            node {
                                id
                                quantity
                                merchandise {
                                    ... on ProductVariant {
                                        id
                                        title
                                        priceV2 { amount currencyCode }
                                    }
                                }
                            }
                        }
                    }
                }
                userErrors { field message }
            }
        }
        """
        variables = {
            "cartId": cart_id,
            "lines": [{"merchandiseId": merchandise_id, "quantity": quantity}],
        }
        data = await self._storefront_graphql_query(query, variables)
        result = data.get("cartLinesAdd", {})
        errors = result.get("userErrors", [])
        if errors:
            msgs = "; ".join(f"{e.get('field', '')}: {e.get('message', '')}" for e in errors)
            raise ShopifyAPIError(f"cartLinesAdd failed: {msgs}")

        cart = result.get("cart", {})
        lines = []
        for edge in cart.get("lines", {}).get("edges", []):
            node = edge.get("node", {})
            merch = node.get("merchandise", {})
            price = merch.get("priceV2", {})
            lines.append({
                "line_id": node.get("id", ""),
                "quantity": node.get("quantity", 0),
                "variant_id": merch.get("id", ""),
                "variant_title": merch.get("title", ""),
                "price": price.get("amount", "?"),
                "currency": price.get("currencyCode", "USD"),
            })

        return {
            "cart_id": cart.get("id", ""),
            "checkout_url": cart.get("checkoutUrl", ""),
            "total_quantity": cart.get("totalQuantity", 0),
            "lines": lines,
        }

    async def cart_query(self, cart_id: str) -> dict:
        """Query an existing Storefront cart's details.

        Returns:
            {"cart_id", "checkout_url", "total_quantity", "lines": [...]}
        """
        query = """
        query cartQuery($cartId: ID!) {
            cart(id: $cartId) {
                id
                checkoutUrl
                totalQuantity
                lines(first: 25) {
                    edges {
                        node {
                            id
                            quantity
                            merchandise {
                                ... on ProductVariant {
                                    id
                                    title
                                    priceV2 { amount currencyCode }
                                    product { title }
                                }
                            }
                        }
                    }
                }
                cost {
                    totalAmount { amount currencyCode }
                }
            }
        }
        """
        variables = {"cartId": cart_id}
        data = await self._storefront_graphql_query(query, variables)
        cart = data.get("cart")
        if not cart:
            return {"cart_id": cart_id, "checkout_url": None, "total_quantity": 0, "lines": []}

        lines = []
        for edge in cart.get("lines", {}).get("edges", []):
            node = edge.get("node", {})
            merch = node.get("merchandise", {})
            price = merch.get("priceV2", {})
            product = merch.get("product", {})
            lines.append({
                "line_id": node.get("id", ""),
                "quantity": node.get("quantity", 0),
                "variant_id": merch.get("id", ""),
                "variant_title": merch.get("title", ""),
                "product_title": product.get("title", ""),
                "price": price.get("amount", "?"),
                "currency": price.get("currencyCode", "USD"),
            })

        cost = cart.get("cost", {})
        total = cost.get("totalAmount", {})

        return {
            "cart_id": cart.get("id", ""),
            "checkout_url": cart.get("checkoutUrl", ""),
            "total_quantity": cart.get("totalQuantity", 0),
            "total_price": total.get("amount", "?"),
            "currency": total.get("currencyCode", "USD"),
            "lines": lines,
        }

    # ── Product Reviews ────────────────────────────────────────────────────

    async def get_product_reviews(self, product_id: str, limit: int = 10) -> dict:
        """Get product reviews via Shopify Product Reviews app REST API.

        The Shopify Product Reviews app exposes an unpublished REST endpoint:
          GET /admin/product_reviews.json?product_id={id}

        Returns:
            {"reviews": [{id, author, email, rating, title, body, created_at}, ...]}
        """
        numeric_id = _extract_numeric_id(product_id)
        params = {"product_id": numeric_id, "limit": limit}
        return await self._get("/product_reviews.json", params=params)

    # ── Top Selling Products (GraphQL) ─────────────────────────────────────
    # Mirrors Go: GetTopSellingProductIds + GetProductsByIds

    async def get_top_selling_product_ids(self, limit: int = 20) -> list[str]:
        """Get top-selling product IDs by GMV over the last 30 days.

        Queries Shopify Admin GraphQL for recent orders, calculates GMV per
        product, and returns the top N product GIDs. If results are sparse,
        supplements with recently created products.

        Returns:
            List of Shopify product GIDs, e.g. ["gid://shopify/Product/123", ...]
        """
        if limit <= 0:
            return []

        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")

        query = """
        query GetOrders($query: String!) {
            orders(first: 250, query: $query) {
                edges {
                    node {
                        id
                        lineItems(first: 100) {
                            edges {
                                node {
                                    product { id }
                                    quantity
                                    originalTotalSet {
                                        shopMoney { amount }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        """
        variables = {"query": f"created_at:>={cutoff}"}
        data = await self._graphql_query(query, variables)

        # Calculate GMV per product
        product_gmv: dict[str, Decimal] = {}
        order_edges = data.get("orders", {}).get("edges", [])
        for order_edge in order_edges:
            line_item_edges = order_edge.get("node", {}).get("lineItems", {}).get("edges", [])
            for li_edge in line_item_edges:
                li = li_edge.get("node", {})
                product = li.get("product")
                if not product or not product.get("id"):
                    continue
                product_id = product["id"]
                try:
                    amount = Decimal(li.get("originalTotalSet", {}).get("shopMoney", {}).get("amount", "0"))
                except Exception:
                    continue
                product_gmv[product_id] = product_gmv.get(product_id, Decimal("0")) + amount

        # Sort by GMV descending
        sorted_products = sorted(product_gmv.items(), key=lambda x: x[1], reverse=True)
        result = [pid for pid, _ in sorted_products[:limit]]
        result_set = set(result)

        # Supplement with recently created products if results are sparse
        if len(result) < limit:
            recent = await self._get_recently_created_product_ids(
                limit - len(result), result_set
            )
            result.extend(recent)

        return result

    async def _get_recently_created_product_ids(
        self, limit: int, exclude_set: set[str]
    ) -> list[str]:
        """Get recently created product IDs to supplement sparse best-seller results.

        Mirrors Go: getRecentlyCreatedProductIds
        """
        fetch_limit = max(limit * 2, 10)
        query = """
        query GetRecentProducts($first: Int!) {
            products(first: $first, reverse: true) {
                edges {
                    node { id }
                }
            }
        }
        """
        variables = {"first": fetch_limit}
        data = await self._graphql_query(query, variables)

        result: list[str] = []
        edges = data.get("products", {}).get("edges", [])
        for edge in edges:
            pid = edge.get("node", {}).get("id", "")
            if pid and pid not in exclude_set:
                result.append(pid)
                exclude_set.add(pid)
                if len(result) >= limit:
                    break
        return result

    async def get_products_by_ids(self, product_ids: list[str]) -> list[dict]:
        """Get product details by IDs via GraphQL.

        Mirrors Go: GetProductsByIds

        Returns:
            List of product dicts with: id, title, description, vendor, tags,
            handle, productType, featuredImage, variants.
        """
        if not product_ids:
            return []

        query = """
        query GetProductsByIds($ids: [ID!]!) {
            shop { currencyCode }
            nodes(ids: $ids) {
                ... on Product {
                    id
                    title
                    description
                    vendor
                    tags
                    handle
                    productType
                    featuredImage { url }
                    variants(first: 100) {
                        nodes {
                            id
                            title
                            price
                            compareAtPrice
                            sku
                            displayName
                            inventoryPolicy
                            inventoryQuantity
                        }
                    }
                }
            }
        }
        """
        variables = {"ids": product_ids}
        data = await self._graphql_query(query, variables)

        currency = _currency_code_to_symbol(data.get("shop", {}).get("currencyCode"))

        products = []
        for node in data.get("nodes", []):
            if not node or not node.get("id"):
                continue
            variants = []
            for v in node.get("variants", {}).get("nodes", []):
                qty = v.get("inventoryQuantity", 0)
                variants.append({
                    "variant_id": v.get("id", ""),
                    "title": v.get("title", ""),
                    "price": _price_to_float(v.get("price")),
                    "compareAtPrice": _price_to_float(v.get("compareAtPrice")),
                    "sku": v.get("sku", ""),
                    "inventoryQuantity": qty,
                    "in_stock": qty > 0,
                })
            products.append({
                "product_id": node.get("id", ""),
                "title": node.get("title", ""),
                "currency": currency,
                "description": node.get("description", ""),
                "vendor": node.get("vendor", ""),
                "tags": node.get("tags", []),
                "handle": node.get("handle", ""),
                "product_type": node.get("productType", ""),
                "image_url": (node.get("featuredImage") or {}).get("url"),
                "variants": variants,
            })
        return products

    # ── Product Search (GraphQL) ────────────────────────────────────────────

    async def search_products(
        self,
        query: str | None = None,
        color: str | None = None,
        size: str | None = None,
        price_min: float | None = None,
        price_max: float | None = None,
        sort_by: str | None = None,
        limit: int = 10,
    ) -> dict:
        """Search products via Shopify Admin API products query.

        Returns:
            {"found": bool, "total_count": int, "products": [...], "search_mode": "shopify_admin"}
        """
        shopify_query = _build_search_query(query, price_min, price_max)
        sort_key, reverse = _map_sort_key(sort_by)

        # Overfetch to compensate for post-query color/size filtering
        fetch_count = min(limit * 3, 250)

        gql = """
        query SearchProducts($query: String, $sortKey: ProductSortKeys, $reverse: Boolean, $first: Int!) {
            shop { currencyCode }
            products(query: $query, sortKey: $sortKey, reverse: $reverse, first: $first) {
                edges {
                    node {
                        id
                        title
                        description
                        vendor
                        tags
                        handle
                        productType
                        featuredImage { url }
                        options {
                            name
                            values
                        }
                        variants(first: 100) {
                            nodes {
                                id
                                title
                                price
                                compareAtPrice
                                sku
                                displayName
                                inventoryPolicy
                                inventoryQuantity
                                selectedOptions { name value }
                            }
                        }
                    }
                }
            }
        }
        """
        variables = {
            "query": shopify_query,
            "sortKey": sort_key,
            "reverse": reverse,
            "first": fetch_count,
        }
        data = await self._graphql_query(gql, variables)

        currency = _currency_code_to_symbol(data.get("shop", {}).get("currencyCode"))
        edges = data.get("products", {}).get("edges", [])

        products = []
        for edge in edges:
            node = edge.get("node", {})
            product = _parse_product_node(node, currency)
            products.append(product)

        # Post-query color/size filtering
        if color:
            products = [p for p in products if _matches_option(p, color, "color")]
        if size:
            products = [p for p in products if _matches_option(p, size, "size")]

        # Drop products with no in-stock variant (all variants sold out)
        products = [p for p in products if any(v.get("in_stock", False) for v in p.get("variants", []))]

        products = products[:limit]

        return {
            "found": len(products) > 0,
            "total_count": len(products),
            "products": products,
            "search_mode": "shopify_admin",
        }

    # ── Payment Methods (GraphQL) ──────────────────────────────────────────

    async def get_payment_methods(self) -> dict:
        """Get the shop's supported digital wallets via paymentSettings.

        Returns:
            {"supported_digital_wallets": [...]}  (e.g. ["SHOPIFY_PAY", "APPLE_PAY", "GOOGLE_PAY"])
        """
        query = """
        query GetAvailablePaymentMethods {
            shop {
                paymentSettings {
                    supportedDigitalWallets
                }
            }
        }
        """
        data = await self._graphql_query(query)
        settings = (data.get("shop") or {}).get("paymentSettings") or {}
        return {
            "supported_digital_wallets": settings.get("supportedDigitalWallets") or [],
        }

    # ── Shipping & Tax (REST + GraphQL) with single-flight LRU cache ──────

    async def _cached(
        self,
        key: str,
        ttl: float,
        factory: Callable[[], Awaitable[Any]],
    ) -> Any:
        """Single-flight cached fetch with double-checked locking.

        Fast path: lock-free cache read. On miss, acquire per-key lock and
        re-check (another coroutine may have populated it while we waited).
        Factory runs inside the lock so concurrent waiters share one upstream call.

        Locks are created on demand for keys not pre-registered in
        _cache_locks (e.g. delivery_profile:<id> with per-id suffix).
        """
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and cached[0] > now:
            return cached[1]

        # asyncio is single-threaded — dict get/set is atomic, no await between
        # them, so on-demand lock creation is race-free.
        lock = self._cache_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._cache_locks[key] = lock

        async with lock:
            now = time.monotonic()
            cached = self._cache.get(key)
            if cached and cached[0] > now:
                return cached[1]
            value = await factory()
            # Stamp TTL after factory completes so a slow upstream doesn't
            # eat into the TTL window.
            self._cache[key] = (time.monotonic() + ttl, value)
            return value

    async def get_shipping_zones(self) -> list[dict]:
        """REST GET /admin/api/2025-01/shipping_zones.json (5min cached).

        Returns shipping_zones[], each containing:
          - id, name, profile_id
          - countries[] (each with code, name, tax, tax_name, provinces[{code, name, ...}])
          - price_based_shipping_rates[]      ← flat 固定费率(按订单金额区间)
          - weight_based_shipping_rates[]     ← flat 按重量区间
          - carrier_shipping_rate_providers[] ← carrier(UPS/FedEx), 无固定金额

        Not paginated — returns all zones at once (Shopify caps ~100 zones/shop).
        """
        async def _factory() -> list[dict]:
            body = await self._get("/shipping_zones.json")
            return body.get("shipping_zones") or []

        return await self._cached("shipping_zones", 300.0, _factory)

    async def get_shop_tax_inclusion(self) -> dict:
        """GraphQL shop tax/currency/weight_unit (5min cached).

        REST shop.json does NOT return taxesIncluded / taxShipping — must use GraphQL.

        Returns {currency_code, taxes_included, tax_shipping, weight_unit}.
        `weight_unit` (KG/LB/OZ/G) drives weight_based rate condition display.
        """
        query = """
        query GetShopTaxInclusion {
            shop {
                currencyCode
                taxesIncluded
                taxShipping
                weightUnit
            }
        }
        """

        async def _factory() -> dict:
            data = await self._graphql_query(query)
            shop = (data or {}).get("shop") or {}
            return {
                "currency_code": shop.get("currencyCode") or "USD",
                "taxes_included": bool(shop.get("taxesIncluded")),
                "tax_shipping": bool(shop.get("taxShipping")),
                # Shopify WeightUnit enum is GRAMS/KILOGRAMS/OUNCES/POUNDS —
                # map to short display forms for shipping rate conditions.
                "weight_unit": _normalize_weight_unit(shop.get("weightUnit")),
            }

        return await self._cached("shop_tax_inclusion", 300.0, _factory)

    async def get_markets_with_tax(self) -> list[dict]:
        """GraphQL markets with priceInclusions + regions (5min cached).

        Returns active markets' parsed shape:
          [{name, status, price_inclusions: {inclusive_tax_pricing_strategy,
                                             inclusive_duties_pricing_strategy} | None,
            country_codes: [code, ...]}]

        DRAFT markets are excluded — their priceInclusions may not be in effect.

        On `read_markets` scope denial (HTTP 403 / ACCESS_DENIED), raises
        ShopifyAPIError and writes a 1h negative cache marker so tax_rules
        can short-circuit to shop-level without re-hitting upstream every 5min.
        Transient failures (5xx/timeout) are NOT cached negatively.

        Pagination limit: markets(first: 50) and regions(first: 100). Shops
        with >50 markets or a single market with >100 region countries will
        silently lose data — Shopify's documented hard caps are high enough
        that this is acceptable for v1; revisit if a real shop exceeds it.
        """
        query = """
        query GetMarketsWithTax {
            markets(first: 50) {
                nodes {
                    id
                    name
                    type
                    status
                    priceInclusions {
                        inclusiveTaxPricingStrategy
                        inclusiveDutiesPricingStrategy
                    }
                    regions(first: 100) {
                        edges {
                            node {
                                ... on MarketRegionCountry {
                                    code
                                    name
                                }
                            }
                        }
                    }
                }
            }
        }
        """

        async def _factory() -> list[dict]:
            # Negative-cache short-circuit: if a previous call recorded scope
            # denial within the past hour, skip upstream and surface the same
            # error so the caller (tax_rules) falls back to shop-level.
            neg = self._cache.get("markets_negative")
            now = time.monotonic()
            if neg and neg[0] > now:
                raise ShopifyAPIError(
                    "read_markets scope not available (cached negative)",
                    status_code=403,
                )

            try:
                data = await self._graphql_query(query)
            except ShopifyAPIError as e:
                if e.status_code == 403:
                    # Scope missing — long-lived. Cache 1h negative marker.
                    self._cache["markets_negative"] = (now + 3600.0, True)
                raise

            nodes = ((data or {}).get("markets") or {}).get("nodes") or []
            parsed: list[dict] = []
            for m in nodes:
                if (m.get("status") or "").upper() != "ACTIVE":
                    continue
                pi = m.get("priceInclusions")
                region_codes: list[str] = []
                for edge in (m.get("regions") or {}).get("edges", []):
                    code = (edge.get("node") or {}).get("code")
                    if code:
                        region_codes.append(code)
                parsed.append({
                    "name": m.get("name") or "",
                    "status": m.get("status") or "",
                    "price_inclusions": {
                        "inclusive_tax_pricing_strategy": (pi or {}).get("inclusiveTaxPricingStrategy"),
                        "inclusive_duties_pricing_strategy": (pi or {}).get("inclusiveDutiesPricingStrategy"),
                    } if pi else None,
                    "country_codes": region_codes,
                })
            return parsed

        return await self._cached("markets", 300.0, _factory)

    async def get_delivery_profile(self, profile_id: str) -> dict | None:
        """GraphQL deliveryProfile by ID (5min cached).

        The new Shipping Profiles UI (admin -> settings/shipping/profiles/<id>)
        stores rates here, NOT in REST shipping_zones.json. REST zones still
        give zone/country/province structure, but their rate arrays are empty
        for shops using the new profile UI.

        Args:
            profile_id: Full GID (e.g. "gid://shopify/DeliveryProfile/95754977471")
                        as returned by REST shipping_zones[].profile_id.

        Returns parsed shape:
          {id, name, zones: [{id, name, country_codes: [str, ...],
                              methods: [{name, description, active, is_carrier,
                                         price: str|None, currency: str|None,
                                         conditions: [{field, operator, amount, currency}
                                                      | {field, operator, weight, unit}]}]}]}
        Returns None if profile not found. Raises ShopifyAPIError on scope denial
        (read_shipping missing) or transport errors.
        """
        query = """
        query GetDeliveryProfile($id: ID!) {
          deliveryProfile(id: $id) {
            id
            name
            profileLocationGroups {
              locationGroupZones(first: 20) {
                edges {
                  node {
                    zone {
                      id
                      name
                      countries {
                        code { countryCode }
                        name
                      }
                    }
                    methodDefinitions(first: 50) {
                      edges {
                        node {
                          id
                          name
                          description
                          active
                          methodConditions {
                            field
                            operator
                            conditionCriteria {
                              __typename
                              ... on MoneyV2 { amount currencyCode }
                              ... on Weight { value unit }
                            }
                          }
                          rateProvider {
                            __typename
                            ... on DeliveryRateDefinition {
                              id
                              price { amount currencyCode }
                            }
                            ... on DeliveryParticipant {
                              id
                              fixedFee { amount currencyCode }
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
        """

        async def _factory() -> dict | None:
            data = await self._graphql_query(query, {"id": profile_id})
            profile = (data or {}).get("deliveryProfile")
            if not profile:
                return None
            zones_out: list[dict] = []
            for lg in profile.get("profileLocationGroups") or []:
                for z_edge in (lg.get("locationGroupZones") or {}).get("edges", []):
                    zn = (z_edge or {}).get("node") or {}
                    zone = zn.get("zone") or {}
                    country_codes = [
                        (c.get("code") or {}).get("countryCode")
                        for c in zone.get("countries") or []
                        if (c.get("code") or {}).get("countryCode")
                    ]
                    methods_out: list[dict] = []
                    for m_edge in (zn.get("methodDefinitions") or {}).get("edges", []):
                        md = (m_edge or {}).get("node") or {}
                        rp = md.get("rateProvider") or {}
                        is_carrier = rp.get("__typename") == "DeliveryParticipant"
                        price: str | None = None
                        currency: str | None = None
                        if not is_carrier and rp.get("price"):
                            price = rp["price"].get("amount")
                            currency = rp["price"].get("currencyCode")
                        conditions: list[dict] = []
                        for c in md.get("methodConditions") or []:
                            cc = c.get("conditionCriteria") or {}
                            if cc.get("__typename") == "MoneyV2":
                                conditions.append({
                                    "field": c.get("field"),
                                    "operator": c.get("operator"),
                                    "amount": cc.get("amount"),
                                    "currency": cc.get("currencyCode"),
                                })
                            elif cc.get("__typename") == "Weight":
                                conditions.append({
                                    "field": c.get("field"),
                                    "operator": c.get("operator"),
                                    "weight": cc.get("value"),
                                    "unit": cc.get("unit"),
                                })
                        methods_out.append({
                            "name": md.get("name") or "Standard",
                            "description": md.get("description"),
                            "active": bool(md.get("active")),
                            "is_carrier": is_carrier,
                            "price": price,
                            "currency": currency,
                            "conditions": conditions,
                        })
                    zones_out.append({
                        "id": zone.get("id"),
                        "name": zone.get("name"),
                        "country_codes": country_codes,
                        "methods": methods_out,
                    })
            return {
                "id": profile.get("id"),
                "name": profile.get("name"),
                "zones": zones_out,
            }

        return await self._cached(f"delivery_profile:{profile_id}", 300.0, _factory)

    async def get_discounts(self) -> list[dict]:
        """Get all discounts via GraphQL (mirrors Go discounts_and_markets.go).

        Returns list of DiscountNode dicts.
        """
        query = """
        query GetDiscounts {
            automaticDiscountNodes(first: 50) {
                nodes {
                    id
                    automaticDiscount {
                        __typename
                        ... on DiscountAutomaticBasic {
                            title
                            summary
                            status
                            startsAt
                            endsAt
                            customerGets {
                                value {
                                    ... on DiscountPercentage { percentage }
                                    ... on DiscountAmount { amount { amount currencyCode } }
                                }
                                items {
                                    ... on AllDiscountItems { allItems }
                                    ... on DiscountProducts {
                                        products(first: 250) { nodes { id } }
                                        productVariants(first: 250) { nodes { id title price sku availableForSale } }
                                    }
                                    ... on DiscountCollections {
                                        collections(first: 250) { nodes { id } }
                                    }
                                }
                            }
                        }
                        ... on DiscountAutomaticBxgy {
                            title
                            summary
                            status
                            startsAt
                            endsAt
                            customerBuys {
                                items {
                                    ... on AllDiscountItems { allItems }
                                    ... on DiscountProducts {
                                        products(first: 250) { nodes { id } }
                                    }
                                    ... on DiscountCollections {
                                        collections(first: 250) { nodes { id } }
                                    }
                                }
                                value { ... on DiscountQuantity { quantity } }
                            }
                            customerGets {
                                items {
                                    ... on AllDiscountItems { allItems }
                                    ... on DiscountProducts {
                                        products(first: 250) { nodes { id } }
                                    }
                                }
                                value {
                                    ... on DiscountPercentage { percentage }
                                    ... on DiscountAmount { amount { amount currencyCode } }
                                }
                            }
                        }
                        ... on DiscountAutomaticFreeShipping {
                            title
                            summary
                            status
                            startsAt
                            endsAt
                        }
                    }
                }
            }
            codeDiscountNodes(first: 50) {
                nodes {
                    id
                    codeDiscount {
                        __typename
                        ... on DiscountCodeBasic {
                            title
                            summary
                            status
                            startsAt
                            endsAt
                            codes(first: 1) { nodes { code } }
                            customerGets {
                                value {
                                    ... on DiscountPercentage { percentage }
                                    ... on DiscountAmount { amount { amount currencyCode } }
                                }
                                items {
                                    ... on AllDiscountItems { allItems }
                                    ... on DiscountProducts {
                                        products(first: 250) { nodes { id } }
                                        productVariants(first: 250) { nodes { id title price sku availableForSale } }
                                    }
                                    ... on DiscountCollections {
                                        collections(first: 250) { nodes { id } }
                                    }
                                }
                            }
                        }
                        ... on DiscountCodeBxgy {
                            title
                            summary
                            status
                            startsAt
                            endsAt
                            codes(first: 1) { nodes { code } }
                            customerBuys {
                                items {
                                    ... on AllDiscountItems { allItems }
                                    ... on DiscountProducts {
                                        products(first: 250) { nodes { id } }
                                    }
                                    ... on DiscountCollections {
                                        collections(first: 250) { nodes { id } }
                                    }
                                }
                                value { ... on DiscountQuantity { quantity } }
                            }
                            customerGets {
                                items {
                                    ... on AllDiscountItems { allItems }
                                    ... on DiscountProducts {
                                        products(first: 250) { nodes { id } }
                                    }
                                }
                                value {
                                    ... on DiscountPercentage { percentage }
                                    ... on DiscountAmount { amount { amount currencyCode } }
                                }
                            }
                        }
                        ... on DiscountCodeFreeShipping {
                            title
                            summary
                            status
                            startsAt
                            endsAt
                            codes(first: 1) { nodes { code } }
                        }
                    }
                }
            }
        }
        """
        data = await self._graphql_query(query)
        discounts = []

        auto_nodes = (data.get("automaticDiscountNodes") or {}).get("nodes", [])
        for node in auto_nodes:
            discount = _parse_discount_data(node.get("id", ""), node.get("automaticDiscount", {}))
            if discount:
                discounts.append(discount)

        code_nodes = (data.get("codeDiscountNodes") or {}).get("nodes", [])
        for node in code_nodes:
            discount = _parse_discount_data(node.get("id", ""), node.get("codeDiscount", {}))
            if discount:
                discounts.append(discount)

        return discounts


# ── Discount parsing helpers (mirrors Go parseDiscountData) ──────────────

def _parse_discount_data(id: str, data: dict) -> dict | None:
    """Parse a discount node into a structured dict (mirrors Go DiscountNode)."""
    if not data:
        return None

    title = data.get("title", "")
    summary = data.get("summary", "")
    status = data.get("status", "")
    starts_at = data.get("startsAt", "")
    ends_at = data.get("endsAt")

    discount_type = "Unknown"
    discount_value = ""
    applies_to = "all"
    product_ids: list[str] = []
    collection_ids: list[str] = []
    variant_ids: list[str] = []
    variants: list[dict] = []
    codes: list[str] = []
    buy_quantity: str | None = None

    typename = data.get("__typename", "")
    if "FreeShipping" in typename:
        discount_type = "Free Shipping"
    elif "Bxgy" in typename:
        discount_type = "Buy X Get Y"

    # Extract codes (for code discounts)
    if "codes" in data:
        code_nodes = data.get("codes", {}).get("nodes", [])
        for cn in code_nodes:
            code = cn.get("code", "")
            if code:
                codes.append(code)

    # BXGY discounts carry customerBuys; extract buy_quantity.
    customer_buys = data.get("customerBuys", {})
    if customer_buys:
        buy_quantity = customer_buys.get("value", {}).get("quantity")

    customer_gets = data.get("customerGets", {})
    if customer_gets:
        value = customer_gets.get("value", {})
        if "percentage" in value:
            if discount_type == "Unknown":
                discount_type = "Percentage Discount"
            discount_value = f"{value['percentage'] * 100:.0f}%"
        elif "amount" in value:
            amt = value["amount"]
            if discount_type == "Unknown":
                discount_type = "Fixed Amount Discount"
            discount_value = f"{amt.get('amount', '')} {amt.get('currencyCode', '')}"

        items = customer_gets.get("items", {})
        if items.get("allItems"):
            applies_to = "all"
        elif "products" in items:
            applies_to = "products"
            for node in items.get("products", {}).get("nodes", []):
                product_ids.append(node.get("id", ""))
        if "productVariants" in items:
            applies_to = "variants"
            for node in items.get("productVariants", {}).get("nodes", []):
                variant_ids.append(node.get("id", ""))
                variants.append({
                    "id": node.get("id", ""),
                    "title": node.get("title", ""),
                    "price": node.get("price", ""),
                    "sku": node.get("sku", ""),
                    "available": node.get("availableForSale", False),
                })
        if "collections" in items:
            applies_to = "collections"
            for node in items.get("collections", {}).get("nodes", []):
                collection_ids.append(node.get("id", ""))

    if not summary:
        summary = title

    return {
        "id": id,
        "title": title,
        "summary": summary,
        "status": status,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "discount_type": discount_type,
        "discount_value": discount_value,
        "applies_to": applies_to,
        "product_ids": product_ids,
        "collection_ids": collection_ids,
        "variant_ids": variant_ids,
        "variants": variants,
        "codes": codes,
        "buy_quantity": buy_quantity,
    }


# ── Product search helpers ────────────────────────────────────────────────

def _build_search_query(query: str | None, price_min: float | None, price_max: float | None) -> str | None:
    """Build Shopify products query string from search parameters.

    Shopify query syntax: free text + status:active + variant_price:>=N variant_price:<=N
    """
    parts = ["status:active"]
    if query:
        parts.append(query)
    if price_min is not None:
        parts.append(f"variant_price:>={price_min}")
    if price_max is not None:
        parts.append(f"variant_price:<={price_max}")
    return " ".join(parts)


_SORT_KEY_MAP = {
    "price_asc": ("PRICE", False),
    "price_desc": ("PRICE", True),
}


def _map_sort_key(sort_by: str | None) -> tuple[str, bool]:
    """Map tool sort_by parameter to Shopify sortKey and reverse flag."""
    if sort_by in _SORT_KEY_MAP:
        return _SORT_KEY_MAP[sort_by]
    return ("RELEVANCE", False)


def _parse_product_node(node: dict, currency: str) -> dict:
    """Parse a Shopify product node into the standard product dict format."""
    variant_colors: list[str] = []
    variant_sizes: list[str] = []
    for opt in node.get("options", []):
        name_lower = (opt.get("name") or "").lower()
        values = opt.get("values", [])
        if "color" in name_lower or "colour" in name_lower:
            variant_colors = values
        elif "size" in name_lower:
            variant_sizes = values

    variants = []
    for v in node.get("variants", {}).get("nodes", []):
        qty = v.get("inventoryQuantity", 0)
        variants.append({
            "variant_id": v.get("id", ""),
            "title": v.get("title", ""),
            "price": _price_to_float(v.get("price")),
            "compareAtPrice": _price_to_float(v.get("compareAtPrice")),
            "sku": v.get("sku", ""),
            "inventoryQuantity": qty,
            "in_stock": qty > 0,
            "selectedOptions": v.get("selectedOptions", []),
        })

    return {
        "product_id": node.get("id", ""),
        "title": node.get("title", ""),
        "currency": currency,
        "description": node.get("description", ""),
        "vendor": node.get("vendor", ""),
        "tags": node.get("tags", []),
        "handle": node.get("handle", ""),
        "product_type": node.get("productType", ""),
        "image_url": (node.get("featuredImage") or {}).get("url"),
        "variants": variants,
        "variant_colors": variant_colors,
        "variant_sizes": variant_sizes,
    }


def _matches_option(product: dict, value: str, option_name: str) -> bool:
    """Check if a product has a matching value for the given option (color or size).

    Checks both the product-level option values list and variant-level selectedOptions.
    Case-insensitive substring matching.
    """
    value_lower = value.lower()

    # Check product-level option values list
    opt_key = f"variant_{option_name}s"
    for v in product.get(opt_key, []):
        if value_lower in v.lower():
            return True

    # Fallback: check variant selectedOptions
    for variant in product.get("variants", []):
        for opt in variant.get("selectedOptions", []):
            name_lower = (opt.get("name") or "").lower()
            if option_name in name_lower:
                if value_lower in (opt.get("value") or "").lower():
                    return True

    return False


def _extract_numeric_id(gid: str) -> str:
    """Extract numeric ID from Shopify GID format.

    'gid://shopify/Product/12345' -> '12345'
    '12345' -> '12345'
    """
    if not gid:
        return ""
    if "/" in gid:
        return gid.rsplit("/", 1)[-1]
    return gid


class ShopifyAPIError(Exception):
    """Shopify API error."""
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code
