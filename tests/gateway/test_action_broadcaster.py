"""Unit tests for action_broadcaster — in-memory SSE fan-out per (shop, visitor_id)."""
import asyncio

import pytest

from src.gateway.services import action_broadcaster


@pytest.mark.asyncio
async def test_subscribe_and_publish_delivers_event():
    q = action_broadcaster.subscribe("shop_a", "visitor_1")
    try:
        action_broadcaster.publish("shop_a", "visitor_1", {"type": "show_card", "action_id": "act_1"})
        event = await asyncio.wait_for(q.get(), timeout=1.0)
        assert event["action_id"] == "act_1"
        assert event["type"] == "show_card"
    finally:
        action_broadcaster.unsubscribe("shop_a", "visitor_1", q)


@pytest.mark.asyncio
async def test_publish_to_wrong_visitor_does_not_deliver():
    q = action_broadcaster.subscribe("shop_a", "visitor_1")
    try:
        action_broadcaster.publish("shop_a", "visitor_2", {"action_id": "act_2"})
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(q.get(), timeout=0.2)
    finally:
        action_broadcaster.unsubscribe("shop_a", "visitor_1", q)


@pytest.mark.asyncio
async def test_publish_to_wrong_shop_does_not_deliver():
    q = action_broadcaster.subscribe("shop_a", "visitor_1")
    try:
        action_broadcaster.publish("shop_b", "visitor_1", {"action_id": "act_3"})
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(q.get(), timeout=0.2)
    finally:
        action_broadcaster.unsubscribe("shop_a", "visitor_1", q)


def test_publish_with_no_subscribers_is_silent():
    # No subscribers — should not raise
    action_broadcaster.publish("shop_x", "visitor_y", {"action_id": "act_4"})


@pytest.mark.asyncio
async def test_multiple_subscribers_all_receive_event():
    q1 = action_broadcaster.subscribe("shop_a", "visitor_1")
    q2 = action_broadcaster.subscribe("shop_a", "visitor_1")
    try:
        action_broadcaster.publish("shop_a", "visitor_1", {"action_id": "act_5"})
        e1 = await asyncio.wait_for(q1.get(), timeout=1.0)
        e2 = await asyncio.wait_for(q2.get(), timeout=1.0)
        assert e1["action_id"] == "act_5"
        assert e2["action_id"] == "act_5"
    finally:
        action_broadcaster.unsubscribe("shop_a", "visitor_1", q1)
        action_broadcaster.unsubscribe("shop_a", "visitor_1", q2)


def test_unsubscribe_cleans_up_empty_entries():
    q = action_broadcaster.subscribe("shop_c", "visitor_3")
    action_broadcaster.unsubscribe("shop_c", "visitor_3", q)
    # Internal state should be cleaned up
    assert "shop_c" not in action_broadcaster._subscribers
