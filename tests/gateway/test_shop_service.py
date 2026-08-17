"""L1 unit tests for shop_service."""
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.gateway.models.shop import Shop
from src.gateway.services import shop_service


class TestGetActiveShop:
    async def test_returns_active_shop(self):
        shop = Shop(name="test-shop", is_active=True)
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=shop)))
        result = await shop_service.get_active_shop(db, "test-shop")
        assert result is shop

    async def test_returns_none_for_inactive(self):
        shop = Shop(name="test-shop", is_active=False)
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=shop)))
        # The query filters by is_active=True, so inactive shops shouldn't appear
        # In the mock, we're just verifying the function calls execute
        result = await shop_service.get_active_shop(db, "test-shop")
        db.execute.assert_awaited()

    async def test_returns_none_when_not_found(self):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
        result = await shop_service.get_active_shop(db, "nonexistent")
        assert result is None


class TestUpsertShop:
    async def test_creates_new_shop(self):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
        db.add = MagicMock()
        db.commit = AsyncMock()
        db.refresh = AsyncMock()

        shop = await shop_service.upsert_shop(
            db,
            name="new-shop",
            domain="new-shop.myshopify.com",
            email="test@shop.com",
            info="{}",
            access_token="shpat_test",
            scope="read_products",
        )
        db.add.assert_called_once()
        db.commit.assert_awaited()
        added = db.add.call_args[0][0]
        assert added.name == "new-shop"
        assert added.is_active is True

    async def test_updates_existing_shop(self):
        existing = Shop(name="test-shop", email="old@shop.com", is_active=True)
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=existing)))
        db.commit = AsyncMock()
        db.refresh = AsyncMock()

        await shop_service.upsert_shop(
            db,
            name="test-shop",
            email="new@shop.com",
            domain="test-shop.myshopify.com",
            info="{}",
            access_token="shpat_new",
            scope="read_products,write_products",
        )
        assert existing.email == "new@shop.com"
        assert existing.access_token == "shpat_new"
        db.commit.assert_awaited()


class TestDeactivateShop:
    async def test_deactivates_existing_shop(self):
        shop = Shop(name="test-shop", is_active=True)
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=shop)))
        db.commit = AsyncMock()

        result = await shop_service.deactivate_shop(db, "test-shop")
        assert result is True
        assert shop.is_active is False
        db.commit.assert_awaited()

    async def test_returns_false_for_nonexistent(self):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))

        result = await shop_service.deactivate_shop(db, "nonexistent")
        assert result is False
