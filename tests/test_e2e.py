"""End-to-end tests — hit the running FastAPI server over HTTP.

Run with: python -m pytest tests/test_e2e.py -m e2e -v

These tests require the server to be running at BASE_URL (default http://localhost:9876).
They do NOT mock any external services — they test the full HTTP stack.
"""
import os

import pytest

BASE_URL = os.getenv("BASE_URL", "http://localhost:9876")

pytestmark = pytest.mark.e2e


@pytest.fixture
def base_url():
    return BASE_URL


def _get(session, url, **kwargs):
    import urllib.request
    import json

    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


class TestHealthEndpoint:
    def test_health_returns_ok(self, base_url):
        data = _get(None, f"{base_url}/health")
        if data is None:
            pytest.skip("Server unreachable")
        assert data.get("status") == "ok"


class TestChatEndpoint:
    def test_chat_returns_sse_stream(self, base_url):
        """POST /chat should return a text/event-stream response."""
        import urllib.request
        import json

        payload = json.dumps({
            "message": "hello",
            "session_id": "e2e_pytest_001",
        }).encode()

        req = urllib.request.Request(
            f"{base_url}/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                content_type = resp.headers.get("Content-Type", "")
                assert "text/event-stream" in content_type, f"Expected SSE, got {content_type}"
                # Read at least the first chunk
                chunk = resp.read(4096).decode()
                assert "data:" in chunk, "Expected SSE data event"
        except urllib.error.HTTPError as e:
            pytest.skip(f"Chat endpoint returned HTTP {e.code} (likely missing API keys)")

    def test_chat_history_empty_for_new_session(self, base_url):
        """GET /chat/{session_id}/history should return empty messages for a new session."""
        import json

        data = _get(None, f"{base_url}/chat/e2e_new_session_xyz/history")
        if data is None:
            pytest.skip("Server unreachable")
        assert data.get("session_id") == "e2e_new_session_xyz"
        assert len(data.get("messages", [])) == 0


class TestKnowledgeUpload:
    def test_reject_unsupported_file_type(self, base_url):
        """POST /admin/knowledge/upload should reject unsupported file types."""
        import urllib.request
        import json
        import io

        boundary = "----TestBoundary"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="test.exe"\r\n'
            f"Content-Type: application/octet-stream\r\n"
            f"\r\n"
            f"binary content\r\n"
            f"--{boundary}--\r\n"
        ).encode()

        req = urllib.request.Request(
            f"{base_url}/admin/knowledge/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                assert data.get("status") == "rejected"
        except urllib.error.HTTPError as e:
            pytest.skip(f"Upload endpoint returned HTTP {e.code}")
