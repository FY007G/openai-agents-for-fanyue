"""SQLAlchemy async engine + session for gateway (independent from agents' aiomysql pool)."""
from urllib.parse import quote_plus

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src import config

engine = create_async_engine(
    f"mysql+aiomysql://{quote_plus(config.MYSQL_USER)}:{quote_plus(config.MYSQL_PASSWORD)}"
    f"@{config.MYSQL_HOST}:{config.MYSQL_PORT}/{config.GATEWAY_MYSQL_DATABASE}"
    f"?charset=utf8mb4",
    pool_size=config.MYSQL_POOL_MIN_SIZE,
    max_overflow=config.MYSQL_POOL_MAX_SIZE - config.MYSQL_POOL_MIN_SIZE,
    pool_recycle=3600,
)

async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db():
    async with async_session() as session:
        yield session
