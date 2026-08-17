"""Tests for is_past_tense_add_to_cart detector.

The detector distinguishes PAST TENSE (frontend already executed Shopify Cart
API after the user clicked Add-to-Cart) from INTENT (user wants to add, which
the SalesAgent handles as a fresh add_to_cart tool call).
"""
import pytest

from src.agent_core.sales_agent import is_past_tense_add_to_cart


class TestPastTenseAddToCart:
    @pytest.mark.parametrize(
        "text",
        [
            "I've added TANK X to my cart.",
            "I have added TANK X to my cart.",
            "I added TANK X.",
            "I already added it.",
            "Just added TANK X.",
            "Added to cart.",
            "Added it to my cart.",
            "我已把 30 Speeds Massager 加入购物车了。",
            "已经加入购物车",
            "已加入购物车了",
            "カートに追加しました",
            "I've added Cosmic Bracelet (Gold) to my cart.",
        ],
    )
    def test_past_tense_detected(self, text):
        assert is_past_tense_add_to_cart(text) is True

    @pytest.mark.parametrize(
        "text",
        [
            "add TANK X to my cart",
            "I'll take TANK X",
            "加购 TANK X",
            "请帮我加入购物车",
            "I want to buy TANK X",
            "推荐一款手机",
            "Tank x",
            "好",
            "Yes",
            "我想买一件红色连衣裙",
        ],
    )
    def test_intent_not_detected(self, text):
        assert is_past_tense_add_to_cart(text) is False

    def test_empty_and_none(self):
        assert is_past_tense_add_to_cart("") is False
        assert is_past_tense_add_to_cart(None) is False

    def test_case_insensitive(self):
        assert is_past_tense_add_to_cart("I'VE ADDED TANK X") is True
        assert is_past_tense_add_to_cart("added to CART") is True
