"""Bridge service + merchant-takeover route tests (real MySQL, mocked agents)."""

import pytest

from src.gateway.services import bridge_service
from sqlalchemy import select

from src.gateway.models.chat_message import ChatMessage
from src.gateway.models.conversation_ref import ConversationRef


pytestmark = pytest.mark.asyncio


class TestTakeoverLifecycle:
    async def test_start_takeover_registers_merchant_channel(self, db_session):
        bridge = await bridge_service.start_takeover(
            db_session,
            shop_name="shop-a",
            session_id="sess-1",
            channel="whatsapp",
            channel_recipient_id="merchant-A",
            ai_paused=True,
            summary="customer wants a refund",
        )
        assert bridge.status == "active"
        assert bridge.ai_paused is True
        assert await bridge_service.get_shop_for_merchant(
            db_session, "whatsapp", "merchant-A"
        ) == "shop-a"

    async def test_end_takeover_resumes_ai(self, db_session):
        await bridge_service.start_takeover(
            db_session,
            shop_name="shop-a",
            session_id="sess-2",
            channel="whatsapp",
            channel_recipient_id="merchant-A",
        )
        ended = await bridge_service.end_takeover(
            db_session, "shop-a", "sess-2"
        )
        assert ended is not None
        assert ended.status == "ended"
        assert ended.ai_paused is False
        assert await bridge_service.get_active_bridge(
            db_session, "shop-a", "sess-2"
        ) is None


class TestLazyBinding:
    async def test_lazy_bind_uses_shop_of_bound_merchant(self, db_session):
        # Two shops have pending handoffs; shop-b's is OLDER, so a naive
        # global FIFO would bind the wrong one.
        await bridge_service.auto_start_from_handoff(
            db_session, "shop-b", "sess-b", summary="b"
        )
        await bridge_service.auto_start_from_handoff(
            db_session, "shop-a", "sess-a", summary="a"
        )
        await bridge_service.register_merchant_channel(
            db_session, "shop-a", "whatsapp", "merchant-A"
        )

        result = await bridge_service.handle_merchant_reply(
            db_session,
            channel="whatsapp",
            recipient_id="merchant-A",
            text="我来处理",
            message_id="wa-msg-001",
        )
        assert result == {"shop_name": "shop-a", "session_id": "sess-a"}

        bound = await bridge_service.get_active_bridge(
            db_session, "shop-a", "sess-a"
        )
        assert bound is not None
        assert bound.channel == "whatsapp"
        assert bound.channel_recipient_id == "merchant-A"
        assert bound.ai_paused is True

        # shop-b's pending handoff must remain untouched.
        still_pending = await bridge_service.get_active_bridge(
            db_session, "shop-b", "sess-b"
        )
        assert still_pending is not None
        assert still_pending.channel == "pending"

    async def test_duplicate_message_id_ignored(self, db_session):
        await bridge_service.start_takeover(
            db_session,
            shop_name="shop-a",
            session_id="sess-3",
            channel="messenger",
            channel_recipient_id="psid-123",
        )
        first = await bridge_service.handle_merchant_reply(
            db_session,
            channel="messenger",
            recipient_id="psid-123",
            text="收到",
            message_id="mid-001",
        )
        assert first is not None
        second = await bridge_service.handle_merchant_reply(
            db_session,
            channel="messenger",
            recipient_id="psid-123",
            text="收到",
            message_id="mid-001",
        )
        assert second is None


class TestChatRouteTakeover:
    async def test_chat_emits_done_when_takeover_paused(
        self, client, db_session, mock_agent_stream
    ):
        await bridge_service.start_takeover(
            db_session,
            shop_name="takeover-shop",
            session_id="takeover-sess",
            channel="whatsapp",
            channel_recipient_id="merchant-A",
            ai_paused=True,
        )
        async with client.stream(
            "POST",
            "/api/chat",
            json={
                "message": "hello",
                "session_id": "takeover-sess",
                "shop_name": "takeover-shop",
            },
        ) as resp:
            assert resp.status_code == 200
            body = (await resp.aread()).decode("utf-8")

        # Agent must be skipped entirely (no "Hello" token from the mock
        # stream), but the frontend still gets its `done` signal.
        assert "event: done" in body
        assert "Hello" not in body


class TestSessionRouting:
    """Multi-session support: [#id] short codes + merchant commands."""

    async def _count_human_replies(self, db_session, session_id: str) -> int:
        stmt = select(ChatMessage).where(
            ChatMessage.session_id == session_id,
            ChatMessage.role == "assistant",
            ChatMessage.agent_name == "human",
        )
        result = await db_session.execute(stmt)
        return len(list(result.scalars().all()))

    async def test_reply_with_short_code_targets_specific_session(self, db_session):
        b1 = await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-1",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )
        await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-2",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )

        result = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"#{b1.id} 我处理第一个", message_id="route-001",
        )
        assert result == {"shop_name": "shop-a", "session_id": "sess-1"}
        assert await self._count_human_replies(db_session, "sess-1") == 1
        assert await self._count_human_replies(db_session, "sess-2") == 0

    async def test_bare_reply_goes_to_latest_active(self, db_session):
        await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-1",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )
        await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-2",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )

        result = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="收到", message_id="route-002",
        )
        assert result == {"shop_name": "shop-a", "session_id": "sess-2"}

    async def test_short_code_takeover_of_pending_bridge(self, db_session):
        pending = await bridge_service.auto_start_from_handoff(
            db_session, "shop-a", "sess-pending", summary="顾客想退货"
        )
        await bridge_service.register_merchant_channel(
            db_session, "shop-a", "whatsapp", "merchant-A"
        )

        result = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"#{pending.id} 我来接管", message_id="route-003",
        )
        assert result == {"shop_name": "shop-a", "session_id": "sess-pending"}

        bound = await bridge_service.get_active_bridge(
            db_session, "shop-a", "sess-pending"
        )
        assert bound is not None
        assert bound.channel == "whatsapp"
        assert bound.channel_recipient_id == "merchant-A"
        assert bound.ai_paused is True
        assert await self._count_human_replies(db_session, "sess-pending") == 1

    async def test_end_command_ends_targeted_session(self, db_session):
        b1 = await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-1",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )
        await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-2",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )

        result = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"结束 #{b1.id}", message_id="route-004",
        )
        assert result is not None
        assert result["command"] == "end"
        assert result["session_id"] == "sess-1"
        assert await bridge_service.get_active_bridge(
            db_session, "shop-a", "sess-1"
        ) is None
        assert await bridge_service.get_active_bridge(
            db_session, "shop-a", "sess-2"
        ) is not None

    async def test_list_command_does_not_inject(self, db_session):
        await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-1",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )
        await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-2",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )

        result = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="列表", message_id="route-005",
        )
        assert result == {"command": "list"}
        assert await self._count_human_replies(db_session, "sess-1") == 0
        assert await self._count_human_replies(db_session, "sess-2") == 0


class TestConversationView:
    """Session short codes + 查看/监控 commands."""

    async def test_conversation_ref_auto_registered_on_message(self, db_session):
        from src.gateway.services import chat_service

        await chat_service.save_user_message(db_session, "shop-a", "sess-v1", "你好")
        ref1 = await chat_service.get_or_create_conversation_ref(
            db_session, "shop-a", "sess-v1"
        )
        ref2 = await chat_service.get_or_create_conversation_ref(
            db_session, "shop-a", "sess-v1"
        )
        assert ref1 == ref2
        ref3 = await chat_service.get_or_create_conversation_ref(
            db_session, "shop-a", "sess-v2"
        )
        assert ref3 != ref1

    async def test_view_command_returns_history(self, db_session):
        from src.gateway.services import chat_service

        await bridge_service.register_merchant_channel(
            db_session, "shop-a", "whatsapp", "merchant-A"
        )
        await chat_service.save_user_message(db_session, "shop-a", "sess-v1", "你好")
        await chat_service.save_event_message(
            db_session, "shop-a", "sess-v1", "message",
            '{"agent": "SalesAgent", "text": "您好！"}',
        )
        ref = await chat_service.get_or_create_conversation_ref(
            db_session, "shop-a", "sess-v1"
        )

        result = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"查看 #{ref}", message_id="view-001",
        )
        assert result == {
            "command": "view",
            "shop_name": "shop-a",
            "session_id": "sess-v1",
        }

    async def test_view_by_bridge_id_fallback(self, db_session):
        b1 = await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-v2",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )
        result = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"历史 #{b1.id}", message_id="view-002",
        )
        assert result == {
            "command": "view",
            "shop_name": "shop-a",
            "session_id": "sess-v2",
        }

    async def test_monitor_toggle(self, db_session):
        await bridge_service.register_merchant_channel(
            db_session, "shop-a", "whatsapp", "merchant-A"
        )
        r1 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="监控 开", message_id="mon-001",
        )
        assert r1 == {"command": "monitor", "enabled": True, "shop_name": "shop-a"}
        assert await bridge_service.get_shop_monitor_enabled(
            db_session, "shop-a"
        ) is True

        r2 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="监控 关", message_id="mon-002",
        )
        assert r2["command"] == "monitor"
        assert r2["enabled"] is False
        assert await bridge_service.get_shop_monitor_enabled(
            db_session, "shop-a"
        ) is False


class TestFocusAndCompactView:
    """Takeover focus + compact session notifications + new commands."""

    async def test_bare_reply_follows_focused_takeover(self, db_session):
        b1 = await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-1",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )
        await bridge_service.start_takeover(
            db_session, shop_name="shop-a", session_id="sess-2",
            channel="whatsapp", channel_recipient_id="merchant-A",
        )

        r1 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"#{b1.id} 我来处理A", message_id="focus-1",
        )
        assert r1["session_id"] == "sess-1"

        # Bare reply now stays on the focused session (A), not the latest (B).
        r2 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="收到", message_id="focus-2",
        )
        assert r2["session_id"] == "sess-1"

        # Switching focus to B redirects subsequent bare replies.
        b2 = await bridge_service.get_active_bridge(
            db_session, "shop-a", "sess-2"
        )
        r3 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"#{b2.id} 我来处理B", message_id="focus-3",
        )
        assert r3["session_id"] == "sess-2"
        r4 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="好的", message_id="focus-4",
        )
        assert r4["session_id"] == "sess-2"

    async def test_pending_list_command(self, db_session):
        await bridge_service.register_merchant_channel(
            db_session, "shop-a", "whatsapp", "merchant-A"
        )
        await bridge_service.auto_start_from_handoff(
            db_session, "shop-a", "sess-p1",
            summary="顾客想退货", customer_id="cust-X",
        )
        result = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="转人工请求列表", message_id="pending-1",
        )
        assert result == {"command": "pending"}

    async def test_session_list_command(self, db_session):
        from src.gateway.services import chat_service

        await bridge_service.register_merchant_channel(
            db_session, "shop-a", "whatsapp", "merchant-A"
        )
        await chat_service.save_user_message(
            db_session, "shop-a", "s-x1", "你好", customer_id="cust-A"
        )
        await chat_service.save_user_message(
            db_session, "shop-a", "s-x2", "你好", customer_id="cust-B"
        )
        r1 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="会话列表", message_id="sessions-1",
        )
        assert r1 == {"command": "sessions"}
        r2 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text="会话列表 cust-A", message_id="sessions-2",
        )
        assert r2 == {"command": "sessions"}

    async def test_subscribe_command(self, db_session):
        from src.gateway.services import chat_service

        await bridge_service.register_merchant_channel(
            db_session, "shop-a", "whatsapp", "merchant-A"
        )
        ref = await chat_service.get_or_create_conversation_ref(
            db_session, "shop-a", "s-sub"
        )
        r1 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"关注 #{ref}", message_id="sub-1",
        )
        assert r1["command"] == "subscribe"
        assert r1["enabled"] is True
        assert await bridge_service.is_session_subscribed(
            db_session, "shop-a", "s-sub"
        ) is True

        r2 = await bridge_service.handle_merchant_reply(
            db_session, channel="whatsapp", recipient_id="merchant-A",
            text=f"取消关注 #{ref}", message_id="sub-2",
        )
        assert r2["command"] == "unsubscribe"
        assert await bridge_service.is_session_subscribed(
            db_session, "shop-a", "s-sub"
        ) is False

    async def test_customer_id_persisted_on_register(self, db_session):
        from src.gateway.services import chat_service

        ref, created = await chat_service.register_conversation(
            db_session, "shop-a", "s-cust", customer_id="cust-42"
        )
        assert created is True
        row = (
            await db_session.execute(
                select(ConversationRef).where(ConversationRef.id == ref.id)
            )
        ).scalars().first()
        assert row.customer_id == "cust-42"
