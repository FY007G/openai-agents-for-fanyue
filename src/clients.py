"""Shared client initialization — singletons for embedding, rerank, product search, Shopify."""
import logging
from typing import Callable

from src import config
from src.external.embedding_client import SiliconFlowEmbeddingClient
from src.external.rerank_client import RerankClient
from src.external.product_search_client import ProductSearchClient, HybridSearchConfig
from src.external.shopify_client import ShopifyClient
from src.external.tracking_client import TrackingClient
from src.external.shop_registry import ShopNotFoundError, get_shop_registry
from src.external.shop_settings import ShopSettingsStore, get_shop_settings_store
from src.external.knowledge_base_manager import KnowledgeBaseManager
from src.external.user_profile_store import UserProfileStore

logger = logging.getLogger(__name__)

# ── Singleton instances (lazily initialized) ────────────────────────────

_embedding_client: SiliconFlowEmbeddingClient | None = None
_rerank_client: RerankClient | None = None
_product_search_client: ProductSearchClient | None = None
_translate_fn: Callable | None = None  # used by knowledge_base_manager only
_shopify_client: ShopifyClient | None = None
_shopify_clients: dict[str, ShopifyClient] = {}
_knowledge_base_manager: KnowledgeBaseManager | None = None
_user_profile_store: UserProfileStore | None = None
_shop_settings_store: ShopSettingsStore | None = None
_tracking_client: TrackingClient | None = None


def get_embedding_client() -> SiliconFlowEmbeddingClient:
    global _embedding_client
    if _embedding_client is None:
        _embedding_client = SiliconFlowEmbeddingClient(
            api_key=config.SILICONFLOW_API_KEY,
            base_url=f"{config.SILICONFLOW_BASE_URL}/embeddings",
            model=config.EMBEDDING_MODEL,
            dimensions=config.EMBEDDING_DIMENSIONS,
            timeout=30,
        )
    return _embedding_client


def get_rerank_client() -> RerankClient:
    global _rerank_client
    if _rerank_client is None:
        _rerank_client = RerankClient(
            api_key=config.SILICONFLOW_API_KEY,
            base_url=f"{config.SILICONFLOW_BASE_URL}/rerank",
            model=config.RERANK_MODEL,
            timeout=30,
        )
    return _rerank_client


async def _litellm_translate(query: str, source_lang: str) -> str | None:
    """Translate query to English using the configured agent model via LiteLLM."""
    try:
        import litellm

        prompt = (
            "Translate the following product search keywords to English. "
            "Keep brand names, model numbers and SKUs verbatim. "
            "Output ONLY the translated keywords, no quotes, no explanation:\n\n"
            f"{query}"
        )
        response = await litellm.acompletion(
            model=config.LLM_PRIMARY_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=256,
            extra_body=config.gemini_thinking_extra_body(),
        )
        text = response.choices[0].message.content or ""
        return text.strip().strip('"\'') or None
    except Exception as e:
        logger.error(f"[translate] LiteLLM translation failed: {e}")
        return None


def get_translate_fn() -> Callable:
    global _translate_fn
    if _translate_fn is None:
        _translate_fn = _litellm_translate
    return _translate_fn


def get_product_search_client() -> ProductSearchClient:
    global _product_search_client
    if _product_search_client is None:
        _product_search_client = ProductSearchClient(
            hosts=[config.ES_HOST],
            username=config.ES_USERNAME,
            password=config.ES_PASSWORD,
            embedding_client=get_embedding_client() if config.HYBRID_SEARCH_ENABLED else None,
            rerank_client=get_rerank_client() if config.RERANK_ENABLED else None,
            hybrid_config=HybridSearchConfig(
                product_hybrid_enabled=config.HYBRID_SEARCH_ENABLED,
                product_rerank_enabled=config.RERANK_ENABLED,
            ),
        )
    return _product_search_client


def get_shopify_client(shop_name: str | None = None) -> ShopifyClient:
    """Return a ShopifyClient for the given shop_name (sync, cache-only).

    Only returns already-cached clients.  For the initial load, use
    ``await get_shopify_client_async(shop_name)`` instead.
    Falls back to static config when *shop_name* is omitted.
    """
    global _shopify_client

    if not shop_name:
        if _shopify_client is None:
            _shopify_client = ShopifyClient(
                shop_domain=config.SHOPIFY_STORE_DOMAIN,
                access_token=config.SHOPIFY_ACCESS_TOKEN,
                storefront_access_token=config.SHOPIFY_STOREFRONT_ACCESS_TOKEN,
            )
        return _shopify_client

    cached = _shopify_clients.get(shop_name)
    if cached is not None:
        return cached

    raise ShopNotFoundError(
        f"ShopifyClient for '{shop_name}' not loaded yet — "
        "call await get_shopify_client_async() first"
    )


async def get_shopify_client_async(shop_name: str | None = None) -> ShopifyClient:
    """Return a ShopifyClient, loading credentials from the registry if needed.

    If *shop_name* is None/empty, falls back to static config (single-tenant).
    Otherwise queries the MySQL shop registry, caches the resulting client.
    Token refresh is handled reactively on 401 via gateway /api/auth/refresh.
    """
    if not shop_name:
        return get_shopify_client()  # static config path

    cached = _shopify_clients.get(shop_name)
    if cached is not None:
        return cached

    registry = get_shop_registry()
    creds = await registry.get_credentials(shop_name)

    # Create 401 callback for reactive token refresh
    from src.external.token_refresh import get_token_refresh_manager
    manager = get_token_refresh_manager()

    async def _on_401_callback() -> None:
        await manager.handle_401(shop_name)

    client = ShopifyClient(
        shop_domain=creds.domain,
        access_token=creds.access_token,
        storefront_access_token=creds.storefront_token,
        _on_401=_on_401_callback,
    )
    _shopify_clients[shop_name] = client
    logger.info("[get_shopify_client] Created ShopifyClient for shop=%s domain=%s", shop_name, creds.domain)
    return client


def update_shopify_client_token(shop_name: str, new_access_token: str) -> None:
    """Update the access token on the cached ShopifyClient for the given shop."""
    cached = _shopify_clients.get(shop_name)
    if cached is not None:
        cached.update_access_token(new_access_token)


def get_active_shop_names() -> list[str]:
    """Return names of shops with cached ShopifyClients."""
    return list(_shopify_clients.keys())


def get_knowledge_base_manager() -> KnowledgeBaseManager:
    global _knowledge_base_manager
    if _knowledge_base_manager is None:
        _knowledge_base_manager = KnowledgeBaseManager(
            hosts=[config.ES_HOST],
            username=config.ES_USERNAME,
            password=config.ES_PASSWORD,
            embedding_client=get_embedding_client(),
            rerank_client=get_rerank_client() if config.RERANK_ENABLED else None,
            translate_fn=get_translate_fn(),
        )
    return _knowledge_base_manager


def get_user_profile_store() -> UserProfileStore:
    global _user_profile_store
    if _user_profile_store is None:
        _user_profile_store = UserProfileStore(db_path=config.USER_PROFILE_DB_PATH)
    return _user_profile_store


def get_shop_settings_client() -> ShopSettingsStore:
    global _shop_settings_store
    if _shop_settings_store is None:
        _shop_settings_store = get_shop_settings_store()
    return _shop_settings_store


def get_tracking_client() -> TrackingClient:
    """Return the singleton TrackingClient for 17track API."""
    global _tracking_client
    if _tracking_client is None:
        _tracking_client = TrackingClient(
            api_key=config.TRACKING_API_KEY,
            base_url=config.TRACKING_BASE_URL,
        )
    return _tracking_client
