"""L1 unit tests for chatbot_service."""
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.gateway.services.chatbot_service import (
    _parse_delimited_json,
    _parse_json,
    _serialize_list,
    get_setting,
    setting_to_out,
    upsert_setting,
)
from src.gateway.models.chatbot_setting import ChatbotSetting


class TestParseJson:
    def test_valid_json_string(self):
        assert _parse_json('{"key": "value"}') == {"key": "value"}

    def test_dict_passthrough(self):
        assert _parse_json({"key": "value"}) == {"key": "value"}

    def test_none_input(self):
        assert _parse_json(None) is None

    def test_empty_string(self):
        assert _parse_json("") is None

    def test_invalid_json(self):
        assert _parse_json("not json") is None

    def test_json_array_returns_none(self):
        assert _parse_json("[1,2,3]") is None


class TestParseDelimitedJson:
    def test_delimited_string(self):
        raw = '{"q":"hi"}|||{"q":"bye"}'
        result = _parse_delimited_json(raw)
        assert len(result) == 2
        assert result[0] == {"q": "hi"}
        assert result[1] == {"q": "bye"}

    def test_list_passthrough(self):
        data = [{"q": "hi"}, {"q": "bye"}]
        assert _parse_delimited_json(data) == data

    def test_none_input(self):
        assert _parse_delimited_json(None) is None

    def test_empty_string(self):
        assert _parse_delimited_json("") is None

    def test_mixed_valid_and_invalid_parts(self):
        raw = '{"q":"hi"}|||invalid|||{"q":"bye"}'
        result = _parse_delimited_json(raw)
        assert len(result) == 2

    def test_single_item(self):
        result = _parse_delimited_json('{"q":"hi"}')
        assert len(result) == 1


class TestSerializeList:
    def test_serializes_list(self):
        items = [{"q": "hi"}, {"q": "bye"}]
        result = _serialize_list(items)
        assert "|||" in result
        assert json.loads(result.split("|||")[0]) == {"q": "hi"}

    def test_none_input(self):
        assert _serialize_list(None) is None

    def test_empty_list(self):
        assert _serialize_list([]) is None


class TestSettingToOut:
    def test_maps_all_fields(self):
        s = ChatbotSetting(
            shop_name="test",
            persona="friendly",
            communication_style="casual",
            bot_name="Bot",
            shop_title="My Shop",
            is_open=True,
            is_live_chat_open=True,
            live_chat_time_ranges='{"tz":"UTC"}',
            timezone="UTC",
            welcome_words="Hi!",
            preset_questions='{"q":"hi"}|||{"q":"bye"}',
            show_greeting_bubble=True,
            theme="dark",
            bot_avatar_type="url",
            bot_avatar_url="https://img.url",
            trigger_icon_url="https://trigger.url",
            trigger_label="Chat",
            trigger_color="#000",
            position="1",
            social_media='{"type":"facebook"}|||{"type":"twitter"}',
            live_chat_name="Agent",
            live_chat_avatar="https://agent.url",
            enable_email=True,
            email_address="a@b.com",
        )
        out = setting_to_out(s)
        assert out.persona == "friendly"
        assert out.bot_name == "Bot"
        assert out.live_chat_time_ranges == {"tz": "UTC"}
        assert len(out.preset_questions) == 2
        assert out.theme == "dark"
        assert len(out.social_media) == 2
        assert out.enable_email is True


class TestUpsertSetting:
    async def test_creates_new_setting(self):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
        db.add = MagicMock()
        db.commit = AsyncMock()
        db.refresh = AsyncMock()

        await upsert_setting(db, "test-shop", {"bot_name": "NewBot", "persona": "friendly"})
        db.add.assert_called_once()
        db.commit.assert_awaited()

    async def test_updates_existing_setting(self):
        existing = ChatbotSetting(shop_name="test-shop", bot_name="OldBot")
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=existing)))
        db.commit = AsyncMock()
        db.refresh = AsyncMock()

        await upsert_setting(db, "test-shop", {"bot_name": "NewBot"})
        assert existing.bot_name == "NewBot"
        db.commit.assert_awaited()


class TestGetSetting:
    async def test_returns_existing(self):
        setting = ChatbotSetting(shop_name="test-shop")
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=setting)))
        result = await get_setting(db, "test-shop")
        assert result is setting

    async def test_returns_none_when_missing(self):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
        result = await get_setting(db, "test-shop")
        assert result is None
