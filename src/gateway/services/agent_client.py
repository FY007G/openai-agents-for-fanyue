"""Agent client — httpx SSE forwarding to agents /chat endpoint."""
import logging
from typing import AsyncIterator

import httpx

from src import config

logger = logging.getLogger(__name__)

# ── Shared httpx client (connection reuse) ───────────────────────────

_shared_client: httpx.AsyncClient | None = None


def get_shared_client() -> httpx.AsyncClient:
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=httpx.Timeout(300.0, connect=10.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
    return _shared_client


async def close_shared_client() -> None:
    global _shared_client
    if _shared_client and not _shared_client.is_closed:
        await _shared_client.aclose()
    _shared_client = None


async def stream_chat(
    message: str,
    session_id: str,
    shop_name: str,
    customer_id: str | None = None,
    customer_email: str | None = None,
    language: str = "en",
) -> AsyncIterator[tuple[str, str]]:
    """Stream SSE events from agents /chat.

    Yields (event_type, data_json) tuples for each complete SSE event.
    """
    payload = {
        "message": message,
        "session_id": session_id,
        "shop_name": shop_name,
        "customer_id": customer_id,
        "customer_email": customer_email,
        "language": language,
    }

    url = f"{config.AGENTS_URL}/chat"
    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0)) as client:
        async with client.stream("POST", url, json=payload) as resp:
            if resp.status_code != 200:
                body = await resp.aread()
                logger.error("[AgentClient] Agents returned %d: %s", resp.status_code, body[:500])
                yield ("error", json.dumps({"detail": f"Agents error: {resp.status_code}"}))
                return

            current_event = "message"
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith("event:"):
                    current_event = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
                    yield (current_event, data)
                    # Reset event type for next SSE block
                    current_event = "message"


async def post_to_agents(path: str, payload: dict, timeout: float = 30.0) -> httpx.Response:
    """Forward a non-streaming POST to agents."""
    client = get_shared_client()
    url = f"{config.AGENTS_URL}{path}"
    return await client.post(url, json=payload)


async def post_analyze(payload: dict) -> dict:
    """POST /events/analyze to agents. Returns parsed JSON response."""
    resp = await post_to_agents("/events/analyze", payload, timeout=300.0)
    if resp.status_code != 200:
        logger.error("[AgentClient] /events/analyze returned %d: %s", resp.status_code, resp.text[:500])
        raise httpx.HTTPStatusError(
            f"Agents returned {resp.status_code}",
            request=resp.request,
            response=resp,
        )
    return resp.json()
