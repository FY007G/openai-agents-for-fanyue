import asyncio
from logging.config import fileConfig
from urllib.parse import quote_plus

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from src import config as app_config

# Import gateway models so Alembic can autogenerate migrations
from src.gateway.models.chat_message import (
    Base,
    ChatMessage,  # noqa: F401
)
from src.gateway.models.chatbot_setting import ChatbotSetting  # noqa: F401
from src.gateway.models.shop import Shop  # noqa: F401
from src.gateway.models.event_analysis import ActionLogRecord, EventStreamRecord  # noqa: F401
from src.gateway.models.tracking import ActionFeedback, BehaviorEvent, MetricHourly, VisitorSession  # noqa: F401
from src.gateway.models.bridge_conversation import BridgeConversation  # noqa: F401
from src.gateway.models.merchant_channel_binding import MerchantChannelBinding  # noqa: F401
from src.gateway.models.conversation_ref import ConversationRef  # noqa: F401
from src.gateway.models.shop_channel_config import ShopChannelConfig  # noqa: F401

config = context.config

# Override sqlalchemy.url from app config.
# Escape `%` to `%%` because alembic.ini uses ConfigParser's BasicInterpolation,
# which treats `%` as interpolation syntax and chokes on URL-encoded passwords
# like `Tianxin%40123`. ConfigParser decodes `%%` back to `%` on read, so the
# actual URL passed to the engine is correct.
_db_url = (
    f"mysql+aiomysql://{quote_plus(app_config.MYSQL_USER)}:{quote_plus(app_config.MYSQL_PASSWORD)}"
    f"@{app_config.MYSQL_HOST}:{app_config.MYSQL_PORT}/{app_config.GATEWAY_MYSQL_DATABASE}"
    f"?charset=utf8mb4"
).replace("%", "%%")
config.set_main_option("sqlalchemy.url", _db_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
