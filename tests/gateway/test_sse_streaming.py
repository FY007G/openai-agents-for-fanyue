"""L2 SSE streaming tests — verify event forwarding + persistence.

Mock agent_client.stream_chat to yield known events,
then verify the SSE output format and DB persistence.
"""
import json
from unittest.mock import patch

import pytest

from src.gateway.models.chat_message import ChatMessage


pytestmark = pytest.mark.asyncio


async def _mock_stream_basic(**kwargs):
    """Default mock: typical chat event sequence."""
    yield ("text", '{"token": "Hello"}')
    yield ("tool_call", '{"tool": "product_search", "status": "calling"}')
    yield ("tool_result", '{"tool": "product_search", "output": "found 2 products"}')
    yield ("message", '{"agent": "SalesAgent", "text": "I found some products!"}')
    yield ("product_cards", '{"cards": [{"title": "Red Dress", "price": "49.99"}]}')
    yield ("done", '{}')


async def _mock_stream_error(**kwargs):
    """Mock that yields an error event."""
    yield ("text", '{"token": "Hi"}')
    yield ("error", '{"detail": "Agents error: 500"}')


async def _mock_stream_empty(**kwargs):
    """Mock that yields nothing (agents returns empty stream)."""
    return
    yield  # make this an async generator


async def _mock_stream_large(**kwargs):
    """Mock that yields 100+ events."""
    for i in range(50):
        yield ("text", json.dumps({"token": f"word{i}"}))
        yield ("message", json.dumps({"agent": "SalesAgent", "text": f"Chunk {i}"}))
    yield ("done", '{}')


class TestSSEFormat:
    """Verify SSE event format is correct (event: type\\ndata: json\\n\\n)."""

    async def test_sse_events_forwarded_correctly(self, client, db_session):
        with patch(
            "src.gateway.services.agent_client.stream_chat",
            side_effect=_mock_stream_basic,
        ):
            async with client.stream(
                "POST",
                "/api/chat",
                json={
                    "message": "show me dresses",
                    "session_id": "sse-test-001",
                    "shop_name": "sse-shop",
                },
            ) as resp:
                assert resp.status_code == 200
                assert "text/event-stream" in resp.headers.get("content-type", "")

                events = []
                current_event = None
                async for line in resp.aiter_lines():
                    if line.startswith("event:"):
                        current_event = line[6:].strip()
                    elif line.startswith("data:"):
                        data = line[5:].strip()
                        events.append((current_event, data))

        event_types = [e[0] for e in events]
        assert "text" in event_types
        assert "tool_call" in event_types
        assert "message" in event_types
        assert "product_cards" in event_types
        assert "done" in event_types

    async def test_sse_format_structure(self, client, db_session):
        """Each SSE event should have event: + data: lines."""
        with patch(
            "src.gateway.services.agent_client.stream_chat",
            side_effect=_mock_stream_basic,
        ):
            async with client.stream(
                "POST",
                "/api/chat",
                json={
                    "message": "hi",
                    "session_id": "sse-test-002",
                    "shop_name": "sse-shop",
                },
            ) as resp:
                content = ""
                async for chunk in resp.aiter_text():
                    content += chunk

        # Each event block should follow SSE format
        blocks = [b.strip() for b in content.split("\n\n") if b.strip()]
        for block in blocks:
            lines = block.split("\n")
            has_event = any(l.startswith("event:") for l in lines)
            has_data = any(l.startswith("data:") for l in lines)
            assert has_event, f"Missing event: line in block: {block}"
            assert has_data, f"Missing data: line in block: {block}"


class TestPersistenceFiltering:
    """Only PERSIST_EVENTS should be saved to DB."""

    async def test_only_persist_events_saved(self, client, db_session):
        with patch(
            "src.gateway.services.agent_client.stream_chat",
            side_effect=_mock_stream_basic,
        ):
            async with client.stream(
                "POST",
                "/api/chat",
                json={
                    "message": "test",
                    "session_id": "sse-persist-001",
                    "shop_name": "sse-shop",
                },
            ) as resp:
                async for _ in resp.aiter_text():
                    pass

        from sqlalchemy import select
        stmt = select(ChatMessage).where(
            ChatMessage.shop_name == "sse-shop",
            ChatMessage.session_id == "sse-persist-001",
        ).order_by(ChatMessage.created_at.asc())
        result = await db_session.execute(stmt)
        messages = list(result.scalars().all())

        roles = [m.role for m in messages]
        # user + tool_call + tool_result + message + product_cards = 5
        assert "user" in roles
        assert "tool_call" in roles
        assert "tool_result" in roles
        assert "message" in roles
        assert "product_cards" in roles
        # text and done should NOT be persisted
        assert "text" not in roles
        assert "done" not in roles
        assert "error" not in roles

    async def test_user_message_is_first(self, client, db_session):
        """User message should be persisted before any event messages."""
        with patch(
            "src.gateway.services.agent_client.stream_chat",
            side_effect=_mock_stream_basic,
        ):
            async with client.stream(
                "POST",
                "/api/chat",
                json={
                    "message": "first msg",
                    "session_id": "sse-persist-002",
                    "shop_name": "sse-shop",
                },
            ) as resp:
                async for _ in resp.aiter_text():
                    pass

        from sqlalchemy import select
        stmt = select(ChatMessage).where(
            ChatMessage.shop_name == "sse-shop",
            ChatMessage.session_id == "sse-persist-002",
        ).order_by(ChatMessage.created_at.asc())
        result = await db_session.execute(stmt)
        messages = list(result.scalars().all())

        assert messages[0].role == "user"
        assert messages[0].content == "first msg"


class TestErrorAndEdgeCases:
    async def test_error_event_forwarded_not_persisted(self, client, db_session):
        with patch(
            "src.gateway.services.agent_client.stream_chat",
            side_effect=_mock_stream_error,
        ):
            async with client.stream(
                "POST",
                "/api/chat",
                json={
                    "message": "trigger error",
                    "session_id": "sse-error-001",
                    "shop_name": "sse-shop",
                },
            ) as resp:
                events = []
                current_event = None
                async for line in resp.aiter_lines():
                    if line.startswith("event:"):
                        current_event = line[6:].strip()
                    elif line.startswith("data:"):
                        events.append((current_event, line[5:].strip()))

        event_types = [e[0] for e in events]
        assert "error" in event_types

        # Error should NOT be persisted
        from sqlalchemy import select
        stmt = select(ChatMessage).where(
            ChatMessage.shop_name == "sse-shop",
            ChatMessage.session_id == "sse-error-001",
        )
        result = await db_session.execute(stmt)
        messages = list(result.scalars().all())
        roles = [m.role for m in messages]
        assert "error" not in roles
        # Only user message
        assert roles == ["user"]

    async def test_empty_stream_only_user_message(self, client, db_session):
        with patch(
            "src.gateway.services.agent_client.stream_chat",
            side_effect=_mock_stream_empty,
        ):
            async with client.stream(
                "POST",
                "/api/chat",
                json={
                    "message": "hello",
                    "session_id": "sse-empty-001",
                    "shop_name": "sse-shop",
                },
            ) as resp:
                async for _ in resp.aiter_text():
                    pass

        from sqlalchemy import select
        stmt = select(ChatMessage).where(
            ChatMessage.shop_name == "sse-shop",
            ChatMessage.session_id == "sse-empty-001",
        )
        result = await db_session.execute(stmt)
        messages = list(result.scalars().all())
        assert len(messages) == 1
        assert messages[0].role == "user"

    async def test_large_stream_no_data_loss(self, client, db_session):
        """100+ events should all be forwarded and correct events persisted."""
        with patch(
            "src.gateway.services.agent_client.stream_chat",
            side_effect=_mock_stream_large,
        ):
            async with client.stream(
                "POST",
                "/api/chat",
                json={
                    "message": "large test",
                    "session_id": "sse-large-001",
                    "shop_name": "sse-shop",
                },
            ) as resp:
                events = []
                current_event = None
                async for line in resp.aiter_lines():
                    if line.startswith("event:"):
                        current_event = line[6:].strip()
                    elif line.startswith("data:"):
                        events.append((current_event, line[5:].strip()))

        # Should have 50 text + 50 message + 1 done + 1 user = 102 events total
        # (user is not an SSE event, it's persisted server-side)
        event_types = [e[0] for e in events]
        assert event_types.count("text") == 50
        assert event_types.count("message") == 50
        assert event_types.count("done") == 1

        # DB should have 1 user + 50 message events (text and done not persisted)
        from sqlalchemy import select
        stmt = select(ChatMessage).where(
            ChatMessage.shop_name == "sse-shop",
            ChatMessage.session_id == "sse-large-001",
        )
        result = await db_session.execute(stmt)
        messages = list(result.scalars().all())
        roles = [m.role for m in messages]
        assert roles.count("user") == 1
        assert roles.count("message") == 50
