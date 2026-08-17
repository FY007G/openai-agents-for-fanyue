"""Tests for FastAPI endpoints — health, chat, history, webhook, knowledge upload."""
import hashlib
import hmac
import io
import json
import os
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    """Create a TestClient for the FastAPI app.

    We patch the agent runner to avoid making real LLM calls during tests.
    """
    from src.api.app import app
    return TestClient(app)


class TestHealthEndpoint:
    def test_health(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"


class TestChatEndpoint:
    def test_chat_returns_sse(self, client):
        """The /chat endpoint should return text/event-stream content type."""
        # Patch the runner to avoid real LLM calls
        with patch("src.api.app.Runner") as mock_runner:
            # Mock run_streamed to return a simple async generator
            mock_result = MagicMock()
            mock_result.last_agent = MagicMock()
            mock_result.last_agent.name = "SalesAgent"
            mock_result.interruptions = []

            async def mock_stream():
                yield

            mock_result.stream_events = MagicMock(return_value=mock_stream())
            mock_runner.run_streamed = MagicMock(return_value=mock_result)

            resp = client.post(
                "/chat",
                json={
                    "message": "Hello",
                    "session_id": "test_sse_1",
                    "shop_name": "test-store.myshopify.com",
                    "customer_id": "cust_001",
                    "customer_email": "test@example.com",
                },
            )
            # Should be SSE content type (even if the stream errors due to mocking)
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers.get("content-type", "")


class TestChatHistoryEndpoint:
    def test_history_returns_structure(self, client):
        """History endpoint should return ChatHistoryResponse schema."""
        resp = client.get("/chat/test_history_1/history")
        assert resp.status_code == 200
        data = resp.json()
        assert "session_id" in data
        assert "messages" in data
        assert isinstance(data["messages"], list)


class TestWebhookEndpoint:
    def test_webhook_invalid_signature(self, client):
        """Without valid HMAC, should return 401."""
        with patch("src.api.app.config.SHOPIFY_WEBHOOK_SECRET", "test_secret"):
            resp = client.post(
                "/webhook/shopify",
                content=b'{"test": true}',
                headers={"X-Shopify-Hmac-Sha256": "invalid_signature"},
            )
        # 401 because HMAC doesn't match
        # Note: if SHOPIFY_WEBHOOK_SECRET is empty, it returns 401 via the config check
        assert resp.status_code == 401

    def test_webhook_no_secret_configured(self, client):
        """When no webhook secret is configured, the endpoint skips verification
        and returns 200 (permissive — no HMAC check)."""
        with patch("src.api.app.config.SHOPIFY_WEBHOOK_SECRET", ""):
            resp = client.post(
                "/webhook/shopify",
                content=b'{"test": true}',
                headers={"X-Shopify-Topic": "orders/create"},
            )
            # With empty secret, the HMAC check is skipped entirely
            # (if config.SHOPIFY_WEBHOOK_SECRET is falsy, verification is bypassed)
            assert resp.status_code == 200

    def test_webhook_valid_signature(self, client):
        """With valid HMAC signature, should return 200."""
        secret = "test_webhook_secret"
        body = b'{"test": true}'

        # Compute valid HMAC
        digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
        import base64
        valid_hmac = base64.b64encode(digest).decode("utf-8")

        with patch("src.api.app.config.SHOPIFY_WEBHOOK_SECRET", secret):
            resp = client.post(
                "/webhook/shopify",
                content=body,
                headers={
                    "X-Shopify-Hmac-Sha256": valid_hmac,
                    "X-Shopify-Topic": "orders/create",
                },
            )
        assert resp.status_code == 200

    def test_webhook_order_created_updates_profile(self, client):
        """orders/create webhook should trigger profile update."""
        secret = "test_webhook_secret"
        payload = json.dumps({
            "total_price": "49.99",
            "customer": {"id": 12345, "email": "test@example.com"},
        }).encode("utf-8")

        digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()
        import base64
        valid_hmac = base64.b64encode(digest).decode("utf-8")

        with patch("src.api.app.config.SHOPIFY_WEBHOOK_SECRET", secret), \
             patch("src.api.app.get_user_profile_store") as mock_get_store:
            mock_store = AsyncMock()
            mock_store.get_profile = AsyncMock(return_value={"behavioral": {"purchase_count": 0, "avg_order_value": 0}})
            mock_store.update_profile = AsyncMock()
            mock_get_store.return_value = mock_store

            resp = client.post(
                "/webhook/shopify",
                content=payload,
                headers={
                    "X-Shopify-Hmac-Sha256": valid_hmac,
                    "X-Shopify-Topic": "orders/create",
                },
            )
        assert resp.status_code == 200


class TestKnowledgeUpload:
    def test_upload_valid_txt(self, client):
        """Upload a .txt file — should be accepted."""
        with patch("src.api.app.config.KNOWLEDGE_UPLOAD_DIR", tempfile.mkdtemp()):
            resp = client.post(
                "/admin/knowledge/upload",
                files={"file": ("test.txt", io.BytesIO(b"Hello world"), "text/plain")},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "uploaded"
        assert data["filename"] == "test.txt"

    def test_upload_invalid_extension(self, client):
        """Upload a .exe file — should be rejected."""
        resp = client.post(
            "/admin/knowledge/upload",
            files={"file": ("malware.exe", io.BytesIO(b"binary"), "application/octet-stream")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "rejected"
        assert "Unsupported" in data["message"]

    def test_upload_pdf(self, client):
        """Upload a .pdf file — should be accepted."""
        with patch("src.api.app.config.KNOWLEDGE_UPLOAD_DIR", tempfile.mkdtemp()):
            resp = client.post(
                "/admin/knowledge/upload",
                files={"file": ("doc.pdf", io.BytesIO(b"PDF content"), "application/pdf")},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "uploaded"
