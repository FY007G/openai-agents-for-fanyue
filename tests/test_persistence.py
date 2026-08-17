"""Tests for persistence — context round-trip, user profile CRUD."""
import json
import sqlite3
import tempfile
from unittest.mock import AsyncMock

import pytest

from src.agent_core.context import AgentContext
from src.external.user_profile_store import UserProfileStore, _deep_merge


# ── User Profile Store ─────────────────────────────────────────────────


class TestUserProfileStore:
    def setup_method(self):
        """Create a temp SQLite DB for each test."""
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self.store = UserProfileStore(db_path=self._tmp.name)

    def teardown_method(self):
        import os
        try:
            os.unlink(self._tmp.name)
        except OSError:
            pass

    @pytest.mark.asyncio
    async def test_create_and_get(self):
        await self.store.upsert_profile("cust_1", {"name": "Alice", "preferences": {"style": "casual"}})
        profile = await self.store.get_profile("cust_1")
        assert profile is not None
        assert profile["name"] == "Alice"
        assert profile["preferences"]["style"] == "casual"

    @pytest.mark.asyncio
    async def test_update_merges(self):
        await self.store.upsert_profile("cust_1", {"name": "Alice", "preferences": {"style": "casual"}})
        merged = await self.store.update_profile("cust_1", {"preferences": {"budget": "mid"}})
        # Deep merge: existing style + new budget
        assert merged["preferences"]["style"] == "casual"
        assert merged["preferences"]["budget"] == "mid"
        assert merged["name"] == "Alice"

    @pytest.mark.asyncio
    async def test_get_missing_returns_none(self):
        profile = await self.store.get_profile("nonexistent")
        assert profile is None

    @pytest.mark.asyncio
    async def test_upsert_replaces(self):
        await self.store.upsert_profile("cust_1", {"name": "Alice"})
        await self.store.upsert_profile("cust_1", {"name": "Bob"})
        profile = await self.store.get_profile("cust_1")
        assert profile["name"] == "Bob"

    @pytest.mark.asyncio
    async def test_update_creates_if_missing(self):
        merged = await self.store.update_profile("new_cust", {"name": "Charlie"})
        assert merged["name"] == "Charlie"
        profile = await self.store.get_profile("new_cust")
        assert profile["name"] == "Charlie"

    @pytest.mark.asyncio
    async def test_corrupt_json_returns_none(self):
        """If the stored JSON is corrupt, get_profile should return None."""
        # Write corrupt data directly
        with sqlite3.connect(self._tmp.name) as conn:
            conn.execute(
                "INSERT INTO user_profiles (customer_id, profile_json) VALUES (?, ?)",
                ("corrupt_cust", "not valid json{{{{"),
            )
            conn.commit()
        profile = await self.store.get_profile("corrupt_cust")
        assert profile is None


class TestDeepMerge:
    def test_shallow_merge(self):
        result = _deep_merge({"a": 1}, {"b": 2})
        assert result == {"a": 1, "b": 2}

    def test_nested_merge(self):
        result = _deep_merge(
            {"preferences": {"style": "casual", "budget": "low"}},
            {"preferences": {"budget": "mid"}},
        )
        assert result["preferences"]["style"] == "casual"
        assert result["preferences"]["budget"] == "mid"

    def test_overwrite_non_dict(self):
        result = _deep_merge({"name": "old"}, {"name": "new"})
        assert result["name"] == "new"

    def test_list_replaced_not_appended(self):
        """Lists are replaced, not merged (as per design)."""
        result = _deep_merge(
            {"colors": ["red"]},
            {"colors": ["blue"]},
        )
        assert result["colors"] == ["blue"]

    def test_empty_updates(self):
        result = _deep_merge({"a": 1}, {})
        assert result == {"a": 1}


# ── Context serialization as persistence proxy ─────────────────────────


class TestContextSerializationForPersistence:
    """Test that context can be serialized/deserialized for Redis persistence."""

    def test_json_serialization_roundtrip(self):
        """Simulate what _save_context/_load_context does with Redis."""
        ctx = AgentContext(
            shop_name="test.myshopify.com",
            customer_id="cust_1",
            conversation_stage="search",
            collected_needs={"budget": "mid", "color": "red"},
        )
        # Serialize (same as model_dump)
        data = ctx.model_dump()
        serialized = json.dumps(data, default=str)

        # Deserialize (same as AgentContext(**data))
        loaded_data = json.loads(serialized)
        restored = AgentContext(**loaded_data)

        assert restored.shop_name == "test.myshopify.com"
        assert restored.conversation_stage == "search"
        assert restored.collected_needs == {"budget": "mid", "color": "red"}

    def test_saved_shopping_state_survives_serialization(self):
        ctx = AgentContext()
        ctx.saved_shopping_state = {
            "stage": "purchase",
            "product_id": "gid://shopify/Product/100",
            "variant_id": "gid://shopify/ProductVariant/101",
            "collected_needs": {"budget": "premium"},
        }
        data = ctx.model_dump()
        serialized = json.dumps(data, default=str)
        loaded = json.loads(serialized)
        restored = AgentContext(**loaded)
        assert restored.saved_shopping_state["stage"] == "purchase"
