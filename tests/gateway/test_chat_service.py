"""L1 unit tests for chat_service."""
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.gateway.services import chat_service


@pytest.fixture
def db():
    """AsyncMock session that tracks added objects."""
    session = AsyncMock()
    session._added = []

    def track_add(obj):
        session._added.append(obj)

    session.add = track_add
    session.commit = AsyncMock()
    # Model chat_service.get_or_create_conversation_ref's SELECT → no row, so
    # the helper falls through to inserting a new ConversationRef.
    result = MagicMock()
    result.scalars.return_value.first.return_value = None
    session.execute.return_value = result
    return session


class TestSaveUserMessage:
    async def test_creates_message_with_correct_fields(self, db):
        msg = await chat_service.save_user_message(db, "shop1", "sess1", "hello")
        assert msg.role == "user"
        assert msg.content == "hello"
        assert msg.shop_name == "shop1"
        assert msg.session_id == "sess1"
        assert msg.agent_name is None
        assert msg.tool_name is None

    async def test_commits_to_db(self, db):
        await chat_service.save_user_message(db, "shop1", "sess1", "hi")
        db.commit.assert_awaited()


class TestSaveEventMessage:
    async def test_message_event_extracts_agent_name(self, db):
        data = json.dumps({"agent": "SalesAgent", "text": "Hi there"})
        msg = await chat_service.save_event_message(db, "shop1", "sess1", "message", data)
        assert msg.role == "message"
        assert msg.agent_name == "SalesAgent"
        assert msg.content == data

    async def test_tool_call_event_extracts_tool_name(self, db):
        data = json.dumps({"tool": "product_search", "status": "calling"})
        msg = await chat_service.save_event_message(db, "shop1", "sess1", "tool_call", data)
        assert msg.role == "tool_call"
        assert msg.tool_name == "product_search"
        assert msg.agent_name is None

    async def test_non_persist_event_returns_none(self, db):
        result = await chat_service.save_event_message(db, "shop1", "sess1", "text", '{"token": "x"}')
        assert result is None
        result = await chat_service.save_event_message(db, "shop1", "sess1", "done", '{}')
        assert result is None
        result = await chat_service.save_event_message(db, "shop1", "sess1", "error", '{"detail":"fail"}')
        assert result is None

    async def test_malformed_json_does_not_crash(self, db):
        msg = await chat_service.save_event_message(db, "shop1", "sess1", "message", "not-json")
        assert msg is not None
        assert msg.agent_name is None
        assert msg.tool_name is None

    async def test_empty_data(self, db):
        msg = await chat_service.save_event_message(db, "shop1", "sess1", "handoff", "")
        assert msg is not None
        assert msg.role == "handoff"

    async def test_product_cards_event(self, db):
        data = json.dumps({"cards": [{"title": "Red Dress"}]})
        msg = await chat_service.save_event_message(db, "shop1", "sess1", "product_cards", data)
        assert msg.role == "product_cards"
        assert msg.agent_name is None
        assert msg.tool_name is None


class TestGetChatHistory:
    async def test_query_filters_and_orders(self, db):
        """Verify the SQLAlchemy statement uses correct filters and ordering."""
        mock_result = MagicMock()
        mock_scalars = MagicMock()
        mock_scalars.all.return_value = []
        mock_result.scalars.return_value = mock_scalars
        db.execute = AsyncMock(return_value=mock_result)

        await chat_service.get_chat_history(db, "shop1", "sess1", limit=10, offset=5)
        db.execute.assert_awaited_once()
        stmt = db.execute.call_args[0][0]
        compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        assert "shop1" in compiled
        assert "sess1" in compiled


class TestGetChatSessions:
    async def test_returns_session_list(self, db):
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([]))
        db.execute = AsyncMock(return_value=mock_result)

        result = await chat_service.get_chat_sessions(db, "shop1")
        assert isinstance(result, list)


class TestGetSessionMessages:
    async def test_filters_by_session(self, db):
        mock_result = MagicMock()
        mock_scalars = MagicMock()
        mock_scalars.all.return_value = []
        mock_result.scalars.return_value = mock_scalars
        db.execute = AsyncMock(return_value=mock_result)

        await chat_service.get_session_messages(db, "shop1", "sess1")
        db.execute.assert_awaited_once()
        stmt = db.execute.call_args[0][0]
        compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        assert "shop1" in compiled
        assert "sess1" in compiled
