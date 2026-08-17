"""Shop ORM — maps existing shops table (Go chatbot-api schema)."""
from sqlalchemy import BigInteger, Boolean, String, Text
from sqlalchemy.orm import Mapped, deferred, mapped_column

from src.gateway.models.chat_message import Base


class Shop(Base):
    __tablename__ = "shops"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    info: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str | None] = mapped_column(String(255))
    access_token: Mapped[str | None] = mapped_column(String(255))
    # Deferred: prod (legacy Shopify app) shops table lacks this column.
    # select(Shop) omits it; accessing shop.refresh_token lazy-loads it and
    # must be guarded by an expire_at == -1 check on prod.
    refresh_token: Mapped[str | None] = deferred(mapped_column(String(255)))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_product_updated: Mapped[bool] = mapped_column(Boolean, default=False)
    scope: Mapped[str | None] = mapped_column(String(1000))
    uninstall_at: Mapped[int | None] = mapped_column(BigInteger)
    expire_at: Mapped[int | None] = mapped_column(BigInteger)
    update_at: Mapped[int | None] = mapped_column(BigInteger)
    create_at: Mapped[int | None] = mapped_column(BigInteger)
    # Added via manual ALTER TABLE (not in Go struct but queried by Python)
    product_lang: Mapped[str | None] = mapped_column(String(10))
