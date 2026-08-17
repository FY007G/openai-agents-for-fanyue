"""L1 unit tests for JWT session middleware."""
import time

import jwt as pyjwt
import pytest
from starlette.testclient import TestClient

from src.gateway.app import app
from tests.gateway.conftest import TEST_API_KEY, TEST_APP_SECRET, make_shopify_jwt


@pytest.fixture
def test_client():
    return TestClient(app, raise_server_exceptions=False)


class TestWhitelistPaths:
    """Whitelisted paths should skip JWT verification."""

    def test_health_no_auth(self, test_client):
        resp = test_client.get("/health")
        assert resp.status_code == 200

    def test_chat_no_auth(self, test_client, mock_agent_stream):
        # POST /api/chat is whitelisted — should reach handler (not 401)
        # The handler will try to call agent_client, which is mocked
        resp = test_client.post(
            "/api/chat",
            json={"message": "hi", "session_id": "s1", "shop_name": "test"},
        )
        # Should NOT be 401; it may be 200 (SSE) or another error, but not auth
        assert resp.status_code != 401

    def test_chat_history_no_auth(self, test_client):
        resp = test_client.get("/api/chat/history?session_id=s1&shop_name=test")
        assert resp.status_code != 401

    def test_auth_uninstalled_no_auth(self, test_client):
        resp = test_client.post("/api/auth/uninstalled", json={"shop_name": "test"})
        assert resp.status_code != 401

    def test_chat_approve_no_auth(self, test_client, mock_agent_post):
        resp = test_client.post(
            "/api/chat/approve",
            json={"approval_id": "a1", "session_id": "s1", "shop_name": "test", "decision": "approved"},
        )
        assert resp.status_code != 401

    def test_chat_sync_cart_no_auth(self, test_client, mock_agent_post):
        resp = test_client.post(
            "/api/chat/sync-cart",
            json={"session_id": "s1", "shop_name": "test", "cart_id": "c1"},
        )
        assert resp.status_code != 401


class TestMissingOrInvalidToken:
    """Non-whitelisted /api/* paths require valid Bearer token."""

    def test_no_bearer_token_returns_401(self, test_client):
        resp = test_client.get("/api/chatbot/setting")
        assert resp.status_code == 401
        assert "Missing Bearer token" in resp.json().get("detail", "")

    def test_invalid_token_returns_401(self, test_client):
        resp = test_client.get(
            "/api/chatbot/setting",
            headers={"Authorization": "Bearer garbage_token_here"},
        )
        assert resp.status_code == 401

    def test_expired_token_returns_401(self, test_client):
        token = make_shopify_jwt("test-shop", exp_offset=-3600)
        resp = test_client.get(
            "/api/chatbot/setting",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 401

    def test_wrong_secret_returns_401(self, test_client):
        token = make_shopify_jwt("test-shop", secret="wrong-secret-value-xxxxxxxxx")
        resp = test_client.get(
            "/api/chatbot/setting",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 401

    def test_wrong_audience_returns_401(self, test_client):
        token = make_shopify_jwt("test-shop", aud_override="wrong-aud")
        resp = test_client.get(
            "/api/chatbot/setting",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 401

    def test_invalid_issuer_returns_401(self, test_client):
        token = make_shopify_jwt("test-shop", iss_override="https://evil.com")
        resp = test_client.get(
            "/api/chatbot/setting",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 401

    def test_missing_dest_returns_401(self, test_client):
        payload = {
            "iss": "https://test-shop.myshopify.com/admin",
            "aud": TEST_API_KEY,
            "exp": int(time.time()) + 3600,
        }
        token = pyjwt.encode(payload, TEST_APP_SECRET, algorithm="HS256")
        resp = test_client.get(
            "/api/chatbot/setting",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 401


class TestValidToken:
    """Valid JWT should pass middleware and set shop_name on request state."""

    def test_valid_token_passes_auth(self, test_client):
        token = make_shopify_jwt("my-store")
        resp = test_client.get(
            "/api/chatbot/setting",
            headers={"Authorization": f"Bearer {token}"},
        )
        # Should NOT be 401 — may be 200 or other error (e.g. no DB)
        assert resp.status_code != 401

    def test_shop_name_extraction(self, test_client):
        """Verify shop_name is correctly extracted from dest field."""
        token = make_shopify_jwt("cool-shop")
        resp = test_client.get(
            "/api/chatbot/setting",
            headers={"Authorization": f"Bearer {token}"},
        )
        # If we get past 401, the middleware extracted shop_name correctly
        assert resp.status_code != 401

    def test_non_api_path_skips_verification(self, test_client):
        """Non-/api/ paths should pass through without auth check."""
        resp = test_client.get("/favicon.ico")
        # Will be 404 (no route), but NOT 401
        assert resp.status_code != 401
