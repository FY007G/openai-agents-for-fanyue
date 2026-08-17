"""WeCom (企业微信自建应用) adapter + webhook tests."""

import base64
import os
import random
import struct
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from src.gateway.channels.wecom import (
    WeComChannelAdapter,
    check_signature,
    decrypt_message,
)


TEST_CORPID = "wwtestcorp0001"
TEST_TOKEN = "testwecomtoken"
# 43-char EncodingAESKey (base64 of a 32-byte key, truncated to 43 chars).
TEST_AES_KEY = base64.b64encode(bytes(range(32))).decode("ascii")[:43]


def _pkcs7_pad(data: bytes, block_size: int = 32) -> bytes:
    pad_len = block_size - (len(data) % block_size)
    return data + bytes([pad_len]) * pad_len


def _encrypt_envelope(plaintext: str, corpid: str = TEST_CORPID) -> str:
    """Encrypt a WeCom-style envelope: random(16) + len(4) + msg + corpid."""
    msg = plaintext.encode("utf-8")
    envelope = (
        bytes(random.randrange(256) for _ in range(16))
        + struct.pack(">I", len(msg))
        + msg
        + corpid.encode("utf-8")
    )
    key = base64.b64decode(TEST_AES_KEY + "=")
    cipher = Cipher(algorithms.AES(key), modes.CBC(key[:16]))
    encryptor = cipher.encryptor()
    encrypted = encryptor.update(_pkcs7_pad(envelope)) + encryptor.finalize()
    return base64.b64encode(encrypted).decode("ascii")


def _signature(timestamp: str, nonce: str, encrypt: str, token: str = TEST_TOKEN) -> str:
    import hashlib

    parts = sorted([token, timestamp, nonce, encrypt])
    return hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()


class TestCrypto:
    def test_check_signature_matches_wecom_ordering(self):
        timestamp, nonce, encrypt = "1700000000", "nonce123", "encrypted-payload"
        sig = _signature(timestamp, nonce, encrypt)
        assert check_signature(TEST_TOKEN, timestamp, nonce, encrypt, sig) is True
        assert check_signature(TEST_TOKEN, timestamp, nonce, encrypt, "bad-sig") is False
        assert check_signature("", timestamp, nonce, encrypt, sig) is False

    def test_decrypt_message_roundtrip(self):
        xml = "<xml><MsgType><![CDATA[text]]></MsgType></xml>"
        encrypt = _encrypt_envelope(xml)
        sig = _signature("1700000000", "nonce123", encrypt)
        assert decrypt_message(
            TEST_AES_KEY, TEST_TOKEN, TEST_CORPID,
            sig, "1700000000", "nonce123", encrypt,
        ) == xml

    def test_decrypt_message_rejects_bad_signature(self):
        xml = "<xml></xml>"
        encrypt = _encrypt_envelope(xml)
        with pytest.raises(ValueError, match="signature mismatch"):
            decrypt_message(
                TEST_AES_KEY, TEST_TOKEN, TEST_CORPID,
                "deadbeef", "1700000000", "nonce123", encrypt,
            )

    def test_decrypt_message_rejects_wrong_corpid(self):
        xml = "<xml></xml>"
        encrypt = _encrypt_envelope(xml, corpid="another-corp")
        sig = _signature("1700000000", "nonce123", encrypt)
        with pytest.raises(ValueError, match="receiveid mismatch"):
            decrypt_message(
                TEST_AES_KEY, TEST_TOKEN, TEST_CORPID,
                sig, "1700000000", "nonce123", encrypt,
            )


class TestAdapterParse:
    def test_parse_xml_text_message(self):
        xml = (
            "<xml>"
            "<ToUserName><![CDATA[wwcorp]]></ToUserName>"
            "<FromUserName><![CDATA[merchant01]]></FromUserName>"
            "<CreateTime>1700000000</CreateTime>"
            "<MsgType><![CDATA[text]]></MsgType>"
            "<Content><![CDATA[我来处理]]></Content>"
            "<MsgId>1000001</MsgId>"
            "</xml>"
        )
        msg = WeComChannelAdapter().parse_xml(xml.encode("utf-8"))
        assert msg is not None
        assert msg.channel == "wecom"
        assert msg.recipient_id == "merchant01"
        assert msg.text == "我来处理"
        assert msg.message_id == "1000001"

    def test_parse_xml_ignores_non_text(self):
        xml = (
            "<xml><MsgType><![CDATA[event]]></MsgType>"
            "<FromUserName><![CDATA[merchant01]]></FromUserName></xml>"
        )
        assert WeComChannelAdapter().parse_xml(xml.encode("utf-8")) is None


class TestAdapterSend:
    async def test_send_text_builds_wecom_payload(self, monkeypatch):
        monkeypatch.setenv("WECOM_CORP_ID", "wwcorp")
        monkeypatch.setenv("WECOM_APP_SECRET", "fake-secret")
        monkeypatch.setenv("WECOM_AGENT_ID", "1000002")

        from src.gateway.channels import wecom as wecom_mod

        wecom_mod._token_cache = {"token": None, "expires_at": 0.0}
        captured = {}

        class FakeResp:
            def __init__(self, payload):
                self._payload = payload

            def json(self):
                return self._payload

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, params=None):
                captured["token_url"] = url
                captured["token_params"] = params
                return FakeResp({"access_token": "fake-token", "expires_in": 7200})

            async def post(self, url, params=None, json=None):
                captured["send_url"] = url
                captured["send_params"] = params
                captured["send_payload"] = json
                return FakeResp({"errcode": 0, "errmsg": "ok"})

        monkeypatch.setattr(wecom_mod.httpx, "AsyncClient", FakeClient)

        ok = await WeComChannelAdapter().send_text("merchant01", "用户: hello")
        assert ok is True
        assert "gettoken" in captured["token_url"]
        assert captured["token_params"] == {
            "corpid": "wwcorp",
            "corpsecret": "fake-secret",
        }
        assert "message/send" in captured["send_url"]
        assert captured["send_params"] == {"access_token": "fake-token"}
        assert captured["send_payload"] == {
            "touser": "merchant01",
            "msgtype": "text",
            "agentid": 1000002,
            "text": {"content": "用户: hello"},
            "safe": 0,
        }


class TestWebhookRoutes:
    async def test_get_verification_decrypts_echostr(self, client, monkeypatch):
        monkeypatch.setenv("WECOM_TOKEN", TEST_TOKEN)
        monkeypatch.setenv("WECOM_ENCODING_AES_KEY", TEST_AES_KEY)
        monkeypatch.setenv("WECOM_CORP_ID", TEST_CORPID)

        echostr = _encrypt_envelope("verify-me-123")
        sig = _signature("1700000000", "nonce123", echostr)
        resp = await client.get(
            "/webhook/wecom",
            params={
                "msg_signature": sig,
                "timestamp": "1700000000",
                "nonce": "nonce123",
                "echostr": echostr,
            },
        )
        assert resp.status_code == 200
        assert resp.text == "verify-me-123"

    async def test_post_injects_merchant_reply(self, client, monkeypatch):
        monkeypatch.setenv("WECOM_TOKEN", TEST_TOKEN)
        monkeypatch.setenv("WECOM_ENCODING_AES_KEY", TEST_AES_KEY)
        monkeypatch.setenv("WECOM_CORP_ID", TEST_CORPID)

        xml = (
            "<xml>"
            "<FromUserName><![CDATA[merchant01]]></FromUserName>"
            "<MsgType><![CDATA[text]]></MsgType>"
            "<Content><![CDATA[收到，我马上处理]]></Content>"
            "<MsgId>2000002</MsgId>"
            "</xml>"
        )
        encrypt = _encrypt_envelope(xml)
        sig = _signature("1700000001", "nonce456", encrypt)

        with patch(
            "src.gateway.routers.webhook_wecom.bridge_service.handle_merchant_reply",
            new=AsyncMock(return_value={"shop_name": "shop-a", "session_id": "sess-1"}),
        ) as mock_handle:
            resp = await client.post(
                "/webhook/wecom",
                json={
                    "msg_signature": sig,
                    "timestamp": "1700000001",
                    "nonce": "nonce456",
                    "encrypt": encrypt,
                },
            )
        assert resp.status_code == 200
        assert resp.text == "success"
        mock_handle.assert_awaited_once()
        kwargs = mock_handle.await_args.kwargs
        assert kwargs["channel"] == "wecom"
        assert kwargs["recipient_id"] == "merchant01"
        assert kwargs["text"] == "收到，我马上处理"
        assert kwargs["message_id"] == "2000002"

    async def test_post_xml_envelope_injects_merchant_reply(self, client, monkeypatch):
        """Observed WeCom wire format: XML body <Encrypt> + query params."""
        monkeypatch.setenv("WECOM_TOKEN", TEST_TOKEN)
        monkeypatch.setenv("WECOM_ENCODING_AES_KEY", TEST_AES_KEY)
        monkeypatch.setenv("WECOM_CORP_ID", TEST_CORPID)

        xml = (
            "<xml>"
            "<FromUserName><![CDATA[merchant01]]></FromUserName>"
            "<MsgType><![CDATA[text]]></MsgType>"
            "<Content><![CDATA[收到]]></Content>"
            "<MsgId>3000003</MsgId>"
            "</xml>"
        )
        encrypt = _encrypt_envelope(xml)
        sig = _signature("1700000001", "nonce456", encrypt)
        envelope = (
            "<xml><ToUserName><![CDATA[wwtestcorp0001]]></ToUserName>"
            f"<Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
        )

        with patch(
            "src.gateway.routers.webhook_wecom.bridge_service.handle_merchant_reply",
            new=AsyncMock(return_value={"shop_name": "shop-a", "session_id": "sess-1"}),
        ) as mock_handle:
            resp = await client.post(
                "/webhook/wecom",
                params={
                    "msg_signature": sig,
                    "timestamp": "1700000001",
                    "nonce": "nonce456",
                },
                content=envelope.encode("utf-8"),
                headers={"Content-Type": "text/xml"},
            )
        assert resp.status_code == 200
        assert resp.text == "success"
        mock_handle.assert_awaited_once()
        kwargs = mock_handle.await_args.kwargs
        assert kwargs["channel"] == "wecom"
        assert kwargs["recipient_id"] == "merchant01"
        assert kwargs["text"] == "收到"
        assert kwargs["message_id"] == "3000003"

    async def test_post_bad_signature_is_ignored(self, client, monkeypatch):
        monkeypatch.setenv("WECOM_TOKEN", TEST_TOKEN)
        monkeypatch.setenv("WECOM_ENCODING_AES_KEY", TEST_AES_KEY)
        monkeypatch.setenv("WECOM_CORP_ID", TEST_CORPID)

        encrypt = _encrypt_envelope("<xml></xml>")
        with patch(
            "src.gateway.routers.webhook_wecom.bridge_service.handle_merchant_reply",
            new=AsyncMock(),
        ) as mock_handle:
            resp = await client.post(
                "/webhook/wecom",
                json={
                    "msg_signature": "badbadbad",
                    "timestamp": "1700000001",
                    "nonce": "nonce456",
                    "encrypt": encrypt,
                },
            )
        assert resp.status_code == 200
        assert resp.text == "success"
        mock_handle.assert_not_awaited()


async def test_env_placeholders_are_not_real():
    """Guard: the template env file must not contain a real WeCom secret."""
    env_path = os.path.join(os.path.dirname(__file__), "..", "..", "gateway.env.local")
    env_path = os.path.abspath(env_path)
    with open(env_path, encoding="utf-8") as f:
        content = f.read()
    assert "WECOM_APP_SECRET=changeme" in content
    assert "WECOM_ENCODING_AES_KEY=changeme" in content
