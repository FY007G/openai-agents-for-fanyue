"""Shared fixtures for gateway tests."""
import time
from unittest.mock import AsyncMock, patch

import httpx
import jwt as pyjwt
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src import config
from src.gateway.models.chat_message import Base

# ── Test config constants ────────────────────────────────────────────────

TEST_APP_SECRET = "test-secret-that-is-at-least-32-bytes-long!!"
TEST_API_KEY = "test-api-key-12345678"


# ── Config patching ─────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def patch_shopify_config(monkeypatch):
    monkeypatch.setattr("src.config.SHOPIFY_APP_SECRET", TEST_APP_SECRET)
    monkeypatch.setattr("src.config.SHOPIFY_APP_API_KEY", TEST_API_KEY)


# ── JWT helpers ─────────────────────────────────────────────────────────


def make_shopify_jwt(
    shop_name: str = "test-shop",
    secret: str = TEST_APP_SECRET,
    api_key: str = TEST_API_KEY,
    iss_override: str | None = None,
    aud_override: str | None = None,
    dest_override: str | None = None,
    exp_offset: int = 3600,
) -> str:
    payload = {
        "iss": iss_override or f"https://{shop_name}.myshopify.com/admin",
        "aud": aud_override or api_key,
        "dest": dest_override or f"https://{shop_name}.myshopify.com",
        "exp": int(time.time()) + exp_offset,
        "sub": "session",
    }
    return pyjwt.encode(payload, secret, algorithm="HS256")


@pytest.fixture
def jwt_token():
    """Factory fixture that generates valid Shopify JWTs."""

    def _make(shop_name: str = "test-shop", **kwargs) -> str:
        return make_shopify_jwt(shop_name=shop_name, **kwargs)

    return _make


@pytest.fixture
def auth_headers(jwt_token):
    """Factory fixture that returns Authorization headers."""

    def _make(shop_name: str = "test-shop") -> dict:
        return {"Authorization": f"Bearer {jwt_token(shop_name)}"}

    return _make


# ── Test database ───────────────────────────────────────────────────────

# Raw DDL for test tables — avoids SQLAlchemy create_all() issues
# with DATETIME(fsp) defaults on some MySQL versions.
_CHAT_MESSAGES_DDL = """
CREATE TABLE IF NOT EXISTS chat_messages (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    shop_name   VARCHAR(255) NOT NULL,
    session_id  VARCHAR(255) NOT NULL,
    `role`      VARCHAR(50) NOT NULL,
    content     TEXT,
    agent_name  VARCHAR(100),
    tool_name   VARCHAR(100),
    created_at  DATETIME(3) DEFAULT CURRENT_TIMESTAMP(3),
    INDEX idx_shop_session (shop_name, session_id),
    INDEX idx_shop_created (shop_name, created_at)
)
"""

_SHOPS_DDL = """
CREATE TABLE IF NOT EXISTS shops (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY,
    name            VARCHAR(255) NOT NULL UNIQUE,
    email           VARCHAR(255) NOT NULL,
    info            TEXT NOT NULL,
    domain          VARCHAR(255),
    access_token    VARCHAR(255),
    refresh_token   VARCHAR(255),
    is_active       BOOLEAN DEFAULT TRUE,
    is_product_updated BOOLEAN DEFAULT FALSE,
    scope           VARCHAR(1000),
    uninstall_at    BIGINT,
    expire_at       BIGINT,
    update_at       BIGINT,
    create_at       BIGINT,
    product_lang    VARCHAR(10)
)
"""

_CHATBOT_SETTINGS_DDL = """
CREATE TABLE IF NOT EXISTS chatbot_settings (
    id                      BIGINT AUTO_INCREMENT PRIMARY KEY,
    shop_name               VARCHAR(255) NOT NULL UNIQUE,
    theme                   VARCHAR(10),
    im_id                   VARCHAR(20),
    bot_avatar_type         VARCHAR(255),
    bot_avatar_url          TEXT,
    bot_name                VARCHAR(255),
    live_chat_name          VARCHAR(255),
    live_chat_avatar        TEXT,
    trigger_icon_type       VARCHAR(255),
    trigger_icon_url        TEXT,
    position                INT,
    powered_removed         BOOLEAN DEFAULT FALSE,
    social_media            TEXT,
    welcome_words           TEXT,
    preset_questions        TEXT,
    is_open                 BOOLEAN DEFAULT FALSE,
    live_chat_time_ranges   VARCHAR(1000),
    timezone                VARCHAR(255),
    is_live_chat_open       BOOLEAN DEFAULT TRUE,
    upload_bot_avatars      TEXT,
    upload_trigger_icons    TEXT,
    upload_live_chat_avatars TEXT,
    trigger_label           VARCHAR(255),
    trigger_color           VARCHAR(255),
    shop_title              VARCHAR(255),
    create_at               BIGINT,
    update_at               BIGINT,
    persona                 TEXT,
    communication_style     TEXT,
    show_greeting_bubble    BOOLEAN DEFAULT TRUE,
    enable_email            BOOLEAN DEFAULT FALSE,
    email_address           VARCHAR(255)
)
"""

_BRIDGE_CONVERSATION_DDL = """
CREATE TABLE IF NOT EXISTS bridge_conversation (
    id                   BIGINT AUTO_INCREMENT PRIMARY KEY,
    shop_name            VARCHAR(255) NOT NULL,
    session_id           VARCHAR(255) NOT NULL,
    channel              VARCHAR(50) NOT NULL,
    channel_recipient_id VARCHAR(255),
    status               VARCHAR(20) NOT NULL DEFAULT 'active',
    ai_paused            BOOLEAN NOT NULL DEFAULT TRUE,
    summary              TEXT,
    customer_id          VARCHAR(255),
    created_at           DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at           DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_bc_shop_session (shop_name, session_id),
    INDEX idx_bc_channel_recipient (channel, channel_recipient_id)
)
"""

_MERCHANT_CHANNEL_BINDING_DDL = """
CREATE TABLE IF NOT EXISTS merchant_channel_binding (
    id                   BIGINT AUTO_INCREMENT PRIMARY KEY,
    shop_name            VARCHAR(255) NOT NULL,
    channel              VARCHAR(50) NOT NULL,
    channel_recipient_id VARCHAR(255) NOT NULL,
    focused_bridge_id    BIGINT,
    created_at           DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_mcb_channel_recipient (channel, channel_recipient_id)
)
"""

_CONVERSATION_REF_DDL = """
CREATE TABLE IF NOT EXISTS conversation_ref (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    shop_name   VARCHAR(255) NOT NULL,
    session_id  VARCHAR(255) NOT NULL,
    customer_id VARCHAR(255),
    subscribed  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_cref_shop_session (shop_name, session_id),
    INDEX idx_cref_shop_customer (shop_name, customer_id)
)
"""

_SHOP_CHANNEL_CONFIG_DDL = """
CREATE TABLE IF NOT EXISTS shop_channel_config (
    shop_name       VARCHAR(255) PRIMARY KEY,
    monitor_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at      DATETIME DEFAULT CURRENT_TIMESTAMP
)
"""

_DROP_TABLES_DDL = [
    "DROP TABLE IF EXISTS shop_channel_config",
    "DROP TABLE IF EXISTS conversation_ref",
    "DROP TABLE IF EXISTS merchant_channel_binding",
    "DROP TABLE IF EXISTS bridge_conversation",
    "DROP TABLE IF EXISTS chat_messages",
    "DROP TABLE IF EXISTS chatbot_settings",
    "DROP TABLE IF EXISTS shops",
]

_DB_URL = (
    f"mysql+aiomysql://{config.MYSQL_USER}:{config.MYSQL_PASSWORD}"
    f"@{config.MYSQL_HOST}:{config.MYSQL_PORT}/chatbot_test?charset=utf8mb4"
)


@pytest.fixture
async def db_engine():
    """Per-test async engine. Creates tables, yields, then drops."""
    from sqlalchemy import text

    engine = create_async_engine(_DB_URL, pool_size=2, max_overflow=0)
    async with engine.begin() as conn:
        for ddl in _DROP_TABLES_DDL:
            await conn.execute(text(ddl))
        await conn.execute(text(_SHOPS_DDL))
        await conn.execute(text(_CHATBOT_SETTINGS_DDL))
        await conn.execute(text(_CHAT_MESSAGES_DDL))
        await conn.execute(text(_BRIDGE_CONVERSATION_DDL))
        await conn.execute(text(_MERCHANT_CHANNEL_BINDING_DDL))
        await conn.execute(text(_CONVERSATION_REF_DDL))
        await conn.execute(text(_SHOP_CHANNEL_CONFIG_DDL))
    yield engine
    async with engine.begin() as conn:
        for ddl in _DROP_TABLES_DDL:
            await conn.execute(text(ddl))
    await engine.dispose()


@pytest.fixture
async def db_session(db_engine):
    """Per-test DB session with rollback isolation."""
    async with db_engine.connect() as conn:
        txn = await conn.begin()
        session_factory = async_sessionmaker(
            bind=conn, class_=AsyncSession, expire_on_commit=False,
        )
        async with session_factory() as session:
            yield session
        await txn.rollback()


# ── HTTP client with DB override ────────────────────────────────────────


@pytest.fixture
async def client(db_session):
    from src.gateway.app import app
    from src.gateway.database import get_db

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


# ── Mock agent_client ───────────────────────────────────────────────────


async def _default_mock_stream(**kwargs):
    yield ("text", '{"token": "Hello"}')
    yield ("tool_call", '{"tool": "product_search", "status": "calling"}')
    yield ("tool_result", '{"tool": "product_search", "output": "found 2 products"}')
    yield ("message", '{"agent": "SalesAgent", "text": "I found some products for you!"}')
    yield ("product_cards", '{"cards": [{"title": "Red Dress", "price": "49.99"}]}')
    yield ("done", '{}')


@pytest.fixture
def mock_agent_stream():
    """Patch agent_client.stream_chat with a configurable async generator."""
    with patch(
        "src.gateway.services.agent_client.stream_chat",
        side_effect=_default_mock_stream,
    ):
        yield


@pytest.fixture
def mock_agent_post():
    """Patch agent_client.post_to_agents to return a mock response."""
    with patch("src.gateway.services.agent_client.post_to_agents") as m:
        m.return_value = httpx.Response(200, json={"status": "ok"})
        yield m


@pytest.fixture
def mock_shopify_calls():
    """Patch shop_service Shopify API calls."""
    with patch("src.gateway.services.shop_service.verify_access_token") as v, \
         patch("src.gateway.services.shop_service.exchange_token") as e, \
         patch("src.gateway.services.shop_service.register_products_webhook") as w:
        v.return_value = {"domain": "test-shop.myshopify.com", "email": "test@shop.com"}
        e.return_value = {"access_token": "shpat_test", "scope": "read_products"}
        w.return_value = True
        yield {"verify": v, "exchange": e, "webhook": w}
