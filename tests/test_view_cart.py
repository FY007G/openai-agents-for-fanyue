"""Tests for view_cart tool — reads cart snapshot from Redis on demand."""
import json
from unittest.mock import AsyncMock, patch

import pytest

from src.agent_core.context import AgentContext
from src.tools.view_cart import do_view_cart


def _cart_snapshot(items: list[dict]) -> dict:
    return {
        "item_count": sum(it["quantity"] for it in items),
        "total_price": 24995,
        "currency": "USD",
        "items": items,
    }


def _snapshot_payload(cart: dict) -> str:
    return json.dumps({"hash": "abc", "snapshot": {"cart": cart}})


@pytest.mark.asyncio
async def test_view_cart_returns_cart_when_present():
    ctx = AgentContext(shop_name="test-shop", session_id="sess-1")
    payload = _snapshot_payload(_cart_snapshot([
        {"title": "Bowl", "variant_title": "Caramel", "quantity": 1, "line_price": 2499},
    ]))
    with patch("src.tools.view_cart.redis_client.lrange", new=AsyncMock(return_value=[payload])):
        result = await do_view_cart(ctx)
    parsed = json.loads(result)
    assert parsed["empty"] is False
    assert parsed["cart"]["items"][0]["title"] == "Bowl"


@pytest.mark.asyncio
async def test_view_cart_empty_when_no_elements():
    ctx = AgentContext(shop_name="test-shop", session_id="sess-1")
    with patch("src.tools.view_cart.redis_client.lrange", new=AsyncMock(return_value=[])):
        result = await do_view_cart(ctx)
    assert json.loads(result) == {"empty": True}


@pytest.mark.asyncio
async def test_view_cart_empty_when_cart_dict_missing():
    ctx = AgentContext(shop_name="test-shop", session_id="sess-1")
    payload = json.dumps({"hash": "abc", "snapshot": {}})
    with patch("src.tools.view_cart.redis_client.lrange", new=AsyncMock(return_value=[payload])):
        result = await do_view_cart(ctx)
    assert json.loads(result) == {"empty": True}


@pytest.mark.asyncio
async def test_view_cart_empty_when_items_list_empty():
    ctx = AgentContext(shop_name="test-shop", session_id="sess-1")
    payload = _snapshot_payload({"item_count": 0, "total_price": 0, "currency": "USD", "items": []})
    with patch("src.tools.view_cart.redis_client.lrange", new=AsyncMock(return_value=[payload])):
        result = await do_view_cart(ctx)
    parsed = json.loads(result)
    assert parsed["empty"] is True
    assert parsed["cart"]["items"] == []


@pytest.mark.asyncio
async def test_view_cart_error_on_decode_failure():
    ctx = AgentContext(shop_name="test-shop", session_id="sess-1")
    with patch("src.tools.view_cart.redis_client.lrange", new=AsyncMock(return_value=["not-json"])):
        result = await do_view_cart(ctx)
    parsed = json.loads(result)
    assert "error" in parsed


@pytest.mark.asyncio
async def test_view_cart_error_on_lrange_exception():
    ctx = AgentContext(shop_name="test-shop", session_id="sess-1")
    with patch("src.tools.view_cart.redis_client.lrange", new=AsyncMock(side_effect=RuntimeError("redis down"))):
        result = await do_view_cart(ctx)
    parsed = json.loads(result)
    assert parsed["error"] == "redis down"


@pytest.mark.asyncio
async def test_view_cart_missing_shop_name():
    ctx = AgentContext(shop_name=None, session_id="sess-1")
    result = await do_view_cart(ctx)
    parsed = json.loads(result)
    assert parsed["error"] == "Missing shop or session context"


@pytest.mark.asyncio
async def test_view_cart_missing_session_id():
    ctx = AgentContext(shop_name="test-shop", session_id=None)
    result = await do_view_cart(ctx)
    parsed = json.loads(result)
    assert parsed["error"] == "Missing shop or session context"
