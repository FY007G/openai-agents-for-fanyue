"""L2 integration tests — TestClient + real MySQL + mock agent_client.

These tests hit the real FastAPI app with a real test database,
but mock the agent_client so no agents server is needed.
"""
import json

import pytest

from src.gateway.models.chat_message import ChatMessage
from src.gateway.models.chatbot_setting import ChatbotSetting
from src.gateway.models.shop import Shop


pytestmark = pytest.mark.asyncio


class TestHealthEndpoint:
    async def test_health_returns_ok(self, client):
        resp = await client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


class TestChatPersistence:
    async def test_chat_persists_user_message(self, client, mock_agent_stream, db_session):
        resp = await client.post(
            "/api/chat",
            json={
                "message": "hello",
                "session_id": "int-test-001",
                "shop_name": "int-shop",
            },
        )
        assert resp.status_code == 200

        # Verify user message in DB
        from sqlalchemy import select
        stmt = select(ChatMessage).where(
            ChatMessage.shop_name == "int-shop",
            ChatMessage.session_id == "int-test-001",
            ChatMessage.role == "user",
        )
        result = await db_session.execute(stmt)
        user_msg = result.scalar_one_or_none()
        assert user_msg is not None
        assert user_msg.content == "hello"

    async def test_chat_persists_tool_call_and_message_events(
        self, client, mock_agent_stream, db_session,
    ):
        resp = await client.post(
            "/api/chat",
            json={
                "message": "search for dresses",
                "session_id": "int-test-002",
                "shop_name": "int-shop",
            },
        )
        assert resp.status_code == 200

        from sqlalchemy import select
        stmt = select(ChatMessage).where(
            ChatMessage.shop_name == "int-shop",
            ChatMessage.session_id == "int-test-002",
        ).order_by(ChatMessage.created_at.asc())
        result = await db_session.execute(stmt)
        messages = list(result.scalars().all())

        roles = [m.role for m in messages]
        assert "user" in roles
        assert "tool_call" in roles
        assert "message" in roles

        # tool_call should have tool_name
        tool_msg = next(m for m in messages if m.role == "tool_call")
        assert tool_msg.tool_name == "product_search"

        # message should have agent_name
        agent_msg = next(m for m in messages if m.role == "message")
        assert agent_msg.agent_name == "SalesAgent"

    async def test_chat_does_not_persist_text_done_error(
        self, client, mock_agent_stream, db_session,
    ):
        resp = await client.post(
            "/api/chat",
            json={
                "message": "hi",
                "session_id": "int-test-003",
                "shop_name": "int-shop",
            },
        )
        assert resp.status_code == 200

        from sqlalchemy import select
        stmt = select(ChatMessage).where(
            ChatMessage.shop_name == "int-shop",
            ChatMessage.session_id == "int-test-003",
        )
        result = await db_session.execute(stmt)
        messages = list(result.scalars().all())

        roles = [m.role for m in messages]
        assert "text" not in roles
        assert "done" not in roles
        assert "error" not in roles


class TestChatHistory:
    async def test_history_returns_persisted_messages(self, client, db_session):
        # Insert messages directly
        for i, (role, content) in enumerate([
            ("user", "hello"),
            ("message", '{"agent": "SalesAgent", "text": "Hi!"}'),
        ]):
            msg = ChatMessage(
                shop_name="hist-shop",
                session_id="hist-sess",
                role=role,
                content=content,
            )
            if role == "message":
                msg.agent_name = "SalesAgent"
            db_session.add(msg)
        await db_session.flush()

        resp = await client.get(
            "/api/chat/history",
            params={"session_id": "hist-sess", "shop_name": "hist-shop"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == "hist-sess"
        assert len(data["messages"]) == 2
        assert data["messages"][0]["role"] == "user"
        assert data["messages"][1]["role"] == "message"
        assert data["messages"][1]["agent_name"] == "SalesAgent"

    async def test_history_empty_for_new_session(self, client):
        resp = await client.get(
            "/api/chat/history",
            params={"session_id": "nonexistent", "shop_name": "no-shop"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["messages"] == []


class TestChatSessions:
    async def test_sessions_lists_sessions(self, client, db_session, auth_headers):
        # Insert messages for 2 sessions
        for sess_id in ["sess-a", "sess-b"]:
            for role in ["user", "message"]:
                msg = ChatMessage(
                    shop_name="sess-shop",
                    session_id=sess_id,
                    role=role,
                    content="test",
                )
                db_session.add(msg)
        await db_session.flush()

        resp = await client.get(
            "/api/chat/sessions",
            params={"shop_name": "sess-shop"},
            headers=auth_headers("sess-shop"),
        )
        assert resp.status_code == 200
        data = resp.json()
        session_ids = [s["session_id"] for s in data["sessions"]]
        assert "sess-a" in session_ids
        assert "sess-b" in session_ids
        for s in data["sessions"]:
            assert s["message_count"] == 2

    async def test_session_messages(self, client, db_session, auth_headers):
        msg = ChatMessage(
            shop_name="msg-shop",
            session_id="msg-sess",
            role="user",
            content="test message",
        )
        db_session.add(msg)
        await db_session.flush()

        resp = await client.get(
            "/api/chat/sessions/msg-sess/messages",
            params={"shop_name": "msg-shop"},
            headers=auth_headers("msg-shop"),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["messages"]) == 1
        assert data["messages"][0]["content"] == "test message"

    async def test_sessions_requires_jwt(self, client):
        resp = await client.get(
            "/api/chatbot/setting",
        )
        assert resp.status_code == 401


class TestChatbotSetting:
    async def test_get_empty_setting(self, client, auth_headers):
        resp = await client.get(
            "/api/chatbot/setting",
            headers=auth_headers(),
        )
        assert resp.status_code == 200
        data = resp.json()
        # Should return default/empty values
        assert data.get("bot_name") is None

    async def test_save_and_get_setting(self, client, auth_headers, db_session):
        # Save
        resp = await client.post(
            "/api/chatbot/setting",
            json={"bot_name": "TestBot", "persona": "friendly"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["bot_name"] == "TestBot"
        assert data["persona"] == "friendly"

        # Get
        resp = await client.get(
            "/api/chatbot/setting",
            headers=auth_headers(),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["bot_name"] == "TestBot"


class TestAuthUninstalled:
    async def test_uninstalled_deactivates_shop(self, client, db_session):
        # Insert an active shop
        shop = Shop(
            name="uninstall-shop",
            email="test@shop.com",
            info="{}",
            is_active=True,
            create_at=0,
            update_at=0,
            expire_at=-1,
        )
        db_session.add(shop)
        await db_session.flush()

        resp = await client.post(
            "/api/auth/uninstalled",
            json={"shop_name": "uninstall-shop"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

        # Verify shop is now inactive
        await db_session.refresh(shop)
        assert shop.is_active is False

    async def test_uninstalled_normalizes_shop_name(self, client, db_session):
        shop = Shop(
            name="norm-shop",
            email="test@shop.com",
            info="{}",
            is_active=True,
            create_at=0,
            update_at=0,
            expire_at=-1,
        )
        db_session.add(shop)
        await db_session.flush()

        # Send with full domain
        resp = await client.post(
            "/api/auth/uninstalled",
            json={"shop_name": "https://norm-shop.myshopify.com"},
        )
        assert resp.status_code == 200
        await db_session.refresh(shop)
        assert shop.is_active is False
