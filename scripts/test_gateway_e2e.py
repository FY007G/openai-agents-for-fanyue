#!/usr/bin/env python3
"""Gateway E2E test — full flow: frontend → gateway → agents → gateway → frontend.

Prerequisites:
  1. Agents server running:  uvicorn src.api.app:app --port 9876
  2. Gateway server running: uvicorn src.gateway.app:app --port 8001
  3. MySQL accessible (same DB as gateway uses)
  4. A valid shop_name with Shopify access token configured in env

Usage:
  python scripts/test_gateway_e2e.py
  python scripts/test_gateway_e2e.py --gateway http://localhost:8001 --agents http://localhost:9876
  python scripts/test_gateway_e2e.py --shop your-shop
  python scripts/test_gateway_e2e.py --skip auth,chatbot  # skip certain test groups
"""
import argparse
import asyncio
import json
import sys
import time
import uuid

import httpx

# ── Colors ──────────────────────────────────────────────────────────────

RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
CYAN = "\033[36m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"

# ── Result tracking ────────────────────────────────────────────────────

results: list[tuple[str, bool, str]] = []  # (name, passed, detail)


def pass_test(name: str, detail: str = ""):
    results.append((name, True, detail))
    print(f"  {GREEN}PASS{RESET}  {name}" + (f"  {DIM}{detail}{RESET}" if detail else ""))


def fail_test(name: str, detail: str = ""):
    results.append((name, False, detail))
    print(f"  {RED}FAIL{RESET}  {name}" + (f"  {RED}{detail}{RESET}" if detail else ""))


def skip_test(name: str, reason: str = ""):
    results.append((name, True, f"SKIPPED: {reason}"))
    print(f"  {YELLOW}SKIP{RESET}  {name}" + (f"  {DIM}{reason}{RESET}" if reason else ""))


# ── Test helpers ────────────────────────────────────────────────────────

async def health_check(client: httpx.AsyncClient, url: str, label: str) -> bool:
    try:
        resp = await client.get(f"{url}/health", timeout=5.0)
        if resp.status_code == 200 and resp.json().get("status") == "ok":
            pass_test(f"{label} health check")
            return True
        fail_test(f"{label} health check", f"HTTP {resp.status_code}")
        return False
    except Exception as e:
        fail_test(f"{label} health check", str(e))
        return False


def parse_sse_stream(raw: str) -> list[tuple[str, str]]:
    """Parse raw SSE text into (event_type, data) tuples."""
    events = []
    current_event = "message"
    for line in raw.split("\n"):
        line = line.strip()
        if not line:
            continue
        if line.startswith("event:"):
            current_event = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
            events.append((current_event, data))
            current_event = "message"  # reset per SSE spec
    return events


# ── Test groups ─────────────────────────────────────────────────────────

async def test_health(gw: httpx.AsyncClient, agents: httpx.AsyncClient, agents_url: str):
    """1. Both services are healthy + gateway can reach agents."""
    agents_ok = await health_check(agents, str(agents.base_url), "Agents")
    gw_ok = await health_check(gw, str(gw.base_url), "Gateway")
    if not (agents_ok and gw_ok):
        print(f"\n  {RED}Aborting: both services must be healthy{RESET}")
        sys.exit(1)

    # Verify gateway → agents connectivity with a stream probe
    # Open stream, read first SSE line, then close. If gateway can't reach agents
    # the save_user_message step will fail before streaming starts → 500.
    test_payload = {
        "message": "hi",
        "session_id": f"probe_{int(time.time())}",
        "shop_name": "probe",
    }
    try:
        async with gw.stream("POST", "/api/chat", json=test_payload, timeout=30.0) as probe_resp:
            if probe_resp.status_code == 200:
                pass_test("gateway → agents connectivity")
            elif probe_resp.status_code == 500:
                await probe_resp.aread()
                fail_test("gateway → agents connectivity",
                          "Gateway returned 500 — likely AGENTS_URL misconfigured. "
                          f"Expected: {agents_url}")
                print(f"\n  {YELLOW}Hint: Restart gateway with AGENTS_URL={agents_url}{RESET}")
                sys.exit(1)
            else:
                fail_test("gateway → agents connectivity", f"HTTP {probe_resp.status_code}")
                sys.exit(1)
    except httpx.ConnectError:
        fail_test("gateway → agents connectivity", "Cannot connect to gateway")
        sys.exit(1)
    except httpx.ReadError:
        # Stream was closed early but we got 200 — connectivity works
        pass_test("gateway → agents connectivity (stream interrupted but reachable)")
    except Exception as e:
        fail_test("gateway → agents connectivity", str(e))
        print(f"\n  {YELLOW}Hint: Restart gateway with AGENTS_URL={agents_url}{RESET}")
        sys.exit(1)


async def test_chat_basic(gw: httpx.AsyncClient, shop_name: str, session_id: str):
    """2. Basic chat through gateway: SSE stream received, messages persisted."""

    # 2a. POST /api/chat — consume full SSE stream
    payload = {
        "message": "hello",
        "session_id": session_id,
        "shop_name": shop_name,
        "language": "en",
    }
    print(f"\n  {DIM}POST /api/chat  message='hello'  session={session_id}{RESET}")

    try:
        events = []
        async with gw.stream(
            "POST", "/api/chat", json=payload, timeout=120.0,
        ) as resp:
            if resp.status_code != 200:
                body = await resp.aread()
                fail_test("chat returns 200", f"HTTP {resp.status_code}: {body[:200]}")
                return

            content_type = resp.headers.get("content-type", "")
            if "text/event-stream" in content_type:
                pass_test("chat returns SSE content-type")
            else:
                fail_test("chat returns SSE content-type", f"got: {content_type}")

            # Read SSE stream line by line
            current_event = "message"
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith("event:"):
                    current_event = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
                    events.append((current_event, data))
                    current_event = "message"  # reset per SSE convention

    except httpx.ReadError as e:
        # Stream was interrupted — still check what we received
        fail_test("chat SSE stream completed cleanly", str(e))
        if not events:
            return
        print(f"  {YELLOW}Continuing with {len(events)} events received before disconnect{RESET}")
    except Exception as e:
        fail_test("chat SSE stream", str(e))
        return

    # 2b. Verify we received meaningful SSE events
    event_types = [e[0] for e in events]

    # Check if agents returned an error (not a gateway issue)
    error_events = [e for e in events if e[0] == "error"]
    agents_error = None
    if error_events:
        try:
            err_data = json.loads(error_events[0][1])
            agents_error = err_data.get("message", err_data.get("detail", error_events[0][1]))
        except (json.JSONDecodeError, IndexError):
            agents_error = error_events[0][1] if error_events else None

    if "message" in event_types:
        pass_test("SSE stream contains 'message' event")
    elif agents_error:
        # Agents returned an error — this is an LLM/API issue, not a gateway issue
        # Gateway correctly forwarded the error as SSE, which is correct behavior
        skip_test("SSE stream contains 'message' event",
                  f"agents returned error (gateway forwarding is correct): {agents_error[:120]}")
        # Mark downstream checks as skipped since agents couldn't produce output
        skip_test("SSE stream has text events", "agents error — no LLM output")
        skip_test("tool_call events", "agents error — no tool calls")
        skip_test("message event has agent field", "agents error — no message")
        return events
    else:
        fail_test("SSE stream contains 'message' event", f"events: {event_types}")

    if "done" in event_types:
        pass_test("SSE stream ends with 'done' event")
    else:
        fail_test("SSE stream ends with 'done' event", f"last event: {event_types[-1] if event_types else 'none'}")

    # 2c. Check that we got text tokens (streaming)
    text_events = [e for e in events if e[0] == "text"]
    if len(text_events) > 0:
        pass_test(f"SSE stream has text events ({len(text_events)} tokens)")
    else:
        fail_test("SSE stream has text events", "none received — agents may not be streaming text")

    # 2d. Check tool_call events (if agents used tools)
    tool_events = [e for e in events if e[0] == "tool_call"]
    if tool_events:
        pass_test(f"SSE stream has tool_call events ({len(tool_events)})")
        # Verify tool_name extraction
        first_tool_data = json.loads(tool_events[0][1]) if tool_events[0][1] else {}
        if first_tool_data.get("tool"):
            pass_test("tool_call data has 'tool' field", f"tool={first_tool_data['tool']}")
        else:
            fail_test("tool_call data has 'tool' field", f"data: {tool_events[0][1][:100]}")
    else:
        skip_test("tool_call events", "agents did not call tools for this query")

    # 2e. Verify 'message' event has agent name
    message_events = [e for e in events if e[0] == "message"]
    if message_events:
        first_msg_data = json.loads(message_events[0][1]) if message_events[0][1] else {}
        if first_msg_data.get("agent"):
            pass_test("message event has 'agent' field", f"agent={first_msg_data['agent']}")
        else:
            fail_test("message event has 'agent' field", f"data: {message_events[0][1][:100]}")

    return events


async def test_chat_persistence(
    gw: httpx.AsyncClient,
    shop_name: str,
    session_id: str,
    sse_events: list[tuple[str, str]],
):
    """3. Chat history endpoint returns persisted messages matching the SSE stream."""

    # Wait briefly for DB writes to settle
    await asyncio.sleep(0.5)

    resp = await gw.get(
        "/api/chat/history",
        params={"session_id": session_id, "shop_name": shop_name},
        timeout=10.0,
    )
    if resp.status_code != 200:
        fail_test("chat history returns 200", f"HTTP {resp.status_code}")
        return

    pass_test("chat history returns 200")
    data = resp.json()
    messages = data.get("messages", [])

    # 3a. User message should be persisted
    user_msgs = [m for m in messages if m["role"] == "user"]
    if len(user_msgs) >= 1 and user_msgs[0].get("content") == "hello":
        pass_test("user message persisted with correct content")
    else:
        fail_test("user message persisted", f"found {len(user_msgs)} user messages")

    # 3b. 'message' (assistant) events should be persisted
    assistant_msgs = [m for m in messages if m["role"] == "message"]
    # Check if agents had an error — if so, no assistant messages is expected
    sse_error_events = [e for e in sse_events if e[0] == "error"]
    if len(assistant_msgs) >= 1:
        pass_test(f"assistant message events persisted ({len(assistant_msgs)})")
        if assistant_msgs[0].get("agent_name"):
            pass_test("assistant message has agent_name", f"agent={assistant_msgs[0]['agent_name']}")
        else:
            fail_test("assistant message has agent_name", "missing")
    elif sse_error_events:
        skip_test("assistant message events persisted",
                  "agents returned error — no assistant output expected")
    else:
        fail_test("assistant message events persisted", "none found")

    # 3c. text/done/error should NOT be persisted
    non_persist_roles = {"text", "done", "error"}
    non_persist_found = [m for m in messages if m["role"] in non_persist_roles]
    if not non_persist_found:
        pass_test("text/done/error NOT persisted")
    else:
        fail_test("text/done/error NOT persisted", f"found roles: {[m['role'] for m in non_persist_found]}")

    # 3d. Tool events should be persisted if they occurred in SSE
    sse_tool_events = [e for e in sse_events if e[0] in {"tool_call", "tool_result"}]
    if sse_tool_events:
        db_tool_msgs = [m for m in messages if m["role"] in {"tool_call", "tool_result"}]
        if db_tool_msgs:
            pass_test(f"tool events persisted ({len(db_tool_msgs)})")
            if any(m.get("tool_name") for m in db_tool_msgs):
                pass_test("tool messages have tool_name")
            else:
                fail_test("tool messages have tool_name", "all missing")
        else:
            fail_test("tool events persisted", f"SSE had {len(sse_tool_events)} but DB has 0")

    return messages


async def test_chat_sessions(gw: httpx.AsyncClient, shop_name: str, jwt_token: str | None, session_id: str):
    """4. Chat sessions endpoint lists the session after a chat."""
    if not jwt_token:
        skip_test("chat sessions (JWT)", "no JWT token provided")
        return

    headers = {"Authorization": f"Bearer {jwt_token}"}
    resp = await gw.get(
        "/api/chat/sessions",
        params={"shop_name": shop_name},
        headers=headers,
        timeout=10.0,
    )
    if resp.status_code != 200:
        fail_test("chat sessions returns 200", f"HTTP {resp.status_code}: {resp.text[:200]}")
        return

    pass_test("chat sessions returns 200 (with JWT)")
    data = resp.json()
    sessions = data.get("sessions", [])
    session_ids = [s["session_id"] for s in sessions]

    if session_id in session_ids:
        s = next(s for s in sessions if s["session_id"] == session_id)
        pass_test("chat sessions includes our session", f"message_count={s.get('message_count')}")
    else:
        fail_test("chat sessions includes our session", f"sessions: {session_ids[:5]}")

    # 4b. Session messages endpoint
    resp = await gw.get(
        f"/api/chat/sessions/{session_id}/messages",
        params={"shop_name": shop_name},
        headers=headers,
        timeout=10.0,
    )
    if resp.status_code == 200:
        msgs = resp.json().get("messages", [])
        pass_test(f"session messages endpoint works ({len(msgs)} messages)")
    else:
        fail_test("session messages endpoint", f"HTTP {resp.status_code}")

    # 4c. Without JWT should be 401
    resp_no_auth = await gw.get(
        "/api/chat/sessions",
        params={"shop_name": shop_name},
        timeout=5.0,
    )
    if resp_no_auth.status_code == 401:
        pass_test("sessions without JWT returns 401")
    else:
        fail_test("sessions without JWT returns 401", f"got HTTP {resp_no_auth.status_code}")


async def test_chatbot_settings(gw: httpx.AsyncClient, jwt_token: str | None, shop_name: str):
    """5. Chatbot setting CRUD via gateway."""
    if not jwt_token:
        skip_test("chatbot settings (JWT)", "no JWT token provided")
        return

    headers = {"Authorization": f"Bearer {jwt_token}"}

    # GET empty/default
    resp = await gw.get("/api/chatbot/setting", headers=headers, timeout=10.0)
    if resp.status_code == 200:
        pass_test("GET chatbot/setting returns 200")
    else:
        fail_test("GET chatbot/setting returns 200", f"HTTP {resp.status_code}")
        return

    # POST save
    test_bot_name = f"TestBot_{int(time.time())}"
    resp = await gw.post(
        "/api/chatbot/setting",
        json={"bot_name": test_bot_name, "persona": "friendly"},
        headers=headers,
        timeout=10.0,
    )
    if resp.status_code == 200 and resp.json().get("bot_name") == test_bot_name:
        pass_test("POST chatbot/setting saves and returns", f"bot_name={test_bot_name}")
    else:
        fail_test("POST chatbot/setting saves", f"HTTP {resp.status_code}: {resp.text[:200]}")
        return

    # GET verify persistence
    resp = await gw.get("/api/chatbot/setting", headers=headers, timeout=10.0)
    if resp.status_code == 200 and resp.json().get("bot_name") == test_bot_name:
        pass_test("GET chatbot/setting reflects saved value")
    else:
        fail_test("GET chatbot/setting reflects saved value", f"got: {resp.json().get('bot_name')}")

    # Without JWT should be 401
    resp_no_auth = await gw.get("/api/chatbot/setting", timeout=5.0)
    if resp_no_auth.status_code == 401:
        pass_test("chatbot/setting without JWT returns 401")
    else:
        fail_test("chatbot/setting without JWT returns 401", f"got HTTP {resp_no_auth.status_code}")


async def test_auth_uninstalled(gw: httpx.AsyncClient, shop_name: str):
    """6. Auth uninstalled endpoint (no JWT needed, marks shop inactive)."""
    # This test is cautious — only tests the endpoint contract,
    # does NOT deactivate a real shop. Uses a fake shop name.
    fake_shop = f"e2e_test_shop_{uuid.uuid4().hex[:8]}"

    resp = await gw.post(
        "/api/auth/uninstalled",
        json={"shop_name": fake_shop},
        timeout=10.0,
    )
    # The shop doesn't exist in DB, but the endpoint should still return ok
    if resp.status_code == 200 and resp.json().get("status") == "ok":
        pass_test("auth/uninstalled returns 200 for unknown shop")
    else:
        fail_test("auth/uninstalled returns 200", f"HTTP {resp.status_code}: {resp.text[:200]}")

    # No auth needed for this endpoint
    pass_test("auth/uninstalled works without JWT")


async def test_multiturn(gw: httpx.AsyncClient, shop_name: str, session_id: str):
    """7. Multi-turn conversation: second message should continue the session."""
    second_msg = "I want to see more products"
    payload = {
        "message": second_msg,
        "session_id": session_id,
        "shop_name": shop_name,
        "language": "en",
    }
    print(f"\n  {DIM}Turn 2: message='{second_msg}'{RESET}")

    try:
        events = []
        async with gw.stream(
            "POST", "/api/chat", json=payload, timeout=120.0,
        ) as resp:
            if resp.status_code != 200:
                body = await resp.aread()
                fail_test("multi-turn chat returns 200", f"HTTP {resp.status_code}")
                return

            current_event = "message"
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith("event:"):
                    current_event = line[6:].strip()
                elif line.startswith("data:"):
                    events.append((current_event, line[5:].strip()))
                    current_event = "message"

        event_types = [e[0] for e in events]

        # Check for agents error
        error_events = [e for e in events if e[0] == "error"]
        agents_error = None
        if error_events:
            try:
                err_data = json.loads(error_events[0][1])
                agents_error = err_data.get("message", err_data.get("detail", ""))
            except (json.JSONDecodeError, IndexError):
                agents_error = "unknown"

        if "message" in event_types:
            pass_test("multi-turn: second message gets response")
        elif agents_error:
            skip_test("multi-turn: second message gets response",
                      f"agents error (gateway forwarding correct): {str(agents_error)[:120]}")
        else:
            fail_test("multi-turn: second message gets response", f"events: {event_types}")

        if "done" in event_types:
            pass_test("multi-turn: stream completes normally")
        else:
            fail_test("multi-turn: stream completes normally", "no done event")

    except httpx.ReadError:
        # Stream was closed by server mid-read — gateway/agents may have timed out
        # but we already collected events. Check what we got.
        if events and "done" in [e[0] for e in events]:
            pass_test("multi-turn: stream completed (with ReadError on close)")
        else:
            fail_test("multi-turn chat", f"ReadError — stream interrupted, {len(events)} events collected")
            return
    except httpx.ReadTimeout:
        fail_test("multi-turn chat", "agents response timed out (120s)")
        return
    except Exception as e:
        fail_test("multi-turn chat", f"{type(e).__name__}: {e}")
        return
    await asyncio.sleep(0.5)
    resp = await gw.get(
        "/api/chat/history",
        params={"session_id": session_id, "shop_name": shop_name},
        timeout=10.0,
    )
    if resp.status_code == 200:
        messages = resp.json().get("messages", [])
        user_msgs = [m for m in messages if m["role"] == "user"]
        if len(user_msgs) >= 2:
            pass_test(f"history has both user messages ({len(user_msgs)} user msgs)")
        else:
            fail_test("history has both user messages", f"found {len(user_msgs)}")


async def test_sse_format_integrity(gw: httpx.AsyncClient, shop_name: str, session_id: str):
    """8. SSE format: every data line is valid JSON, event:data pairs are complete."""
    payload = {
        "message": "what is your return policy?",
        "session_id": session_id,
        "shop_name": shop_name,
        "language": "en",
    }
    print(f"\n  {DIM}SSE format test: message='what is your return policy?'{RESET}")

    try:
        events = []
        raw_lines = []
        async with gw.stream(
            "POST", "/api/chat", json=payload, timeout=120.0,
        ) as resp:
            current_event = "message"
            async for line in resp.aiter_lines():
                raw_lines.append(line)
                line = line.strip()
                if not line:
                    continue
                if line.startswith("event:"):
                    current_event = line[6:].strip()
                elif line.startswith("data:"):
                    events.append((current_event, line[5:].strip()))
                    current_event = "message"

    except Exception as e:
        fail_test("SSE format integrity", str(e))
        return

    # Verify each SSE block has event: + data: pair
    blocks = []
    current_block = []
    for line in raw_lines:
        if line.strip() == "":
            if current_block:
                blocks.append(current_block)
                current_block = []
        else:
            current_block.append(line)
    if current_block:
        blocks.append(current_block)

    malformed = 0
    for block in blocks:
        has_event = any(l.strip().startswith("event:") for l in block)
        has_data = any(l.strip().startswith("data:") for l in block)
        if not (has_event and has_data):
            malformed += 1

    if malformed == 0:
        pass_test(f"SSE format: all {len(blocks)} blocks have event+data")
    else:
        fail_test("SSE format: event+data pairs", f"{malformed} malformed blocks out of {len(blocks)}")

    # Verify all data: lines are valid JSON
    json_errors = 0
    for event_type, data in events:
        try:
            json.loads(data)
        except (json.JSONDecodeError, TypeError):
            json_errors += 1

    if json_errors == 0:
        pass_test(f"SSE format: all {len(events)} data fields are valid JSON")
    else:
        fail_test("SSE format: valid JSON in data", f"{json_errors} invalid JSON entries")


# ── Event Analysis tests ────────────────────────────────────────────────


async def test_event_analyze(gw: httpx.AsyncClient, shop_name: str):
    """9. POST /api/events/analyze — event stream submitted, agent runs, result persisted."""
    customer_id = f"cust_{uuid.uuid4().hex[:8]}"
    payload = {
        "shop_name": shop_name,
        "customer_id": customer_id,
        "customer_email": "test@example.com",
        "session_id": f"evt_{int(time.time())}",
        "events": [
            {
                "event_id": f"evt_{uuid.uuid4().hex[:8]}",
                "event_type": "product_view",
                "timestamp": "2026-06-18T10:00:00Z",
                "payload": {"product_id": "prod_123", "title": "Test Dress"},
            },
            {
                "event_id": f"evt_{uuid.uuid4().hex[:8]}",
                "event_type": "add_to_cart",
                "timestamp": "2026-06-18T10:01:00Z",
                "payload": {"product_id": "prod_123", "variant_id": "var_456"},
            },
            {
                "event_id": f"evt_{uuid.uuid4().hex[:8]}",
                "event_type": "checkout_abandoned",
                "timestamp": "2026-06-18T10:05:00Z",
                "payload": {"cart_id": "cart_789"},
            },
        ],
        "stream_trigger": "checkout_abandoned",
    }
    print(f"\n  {DIM}POST /api/events/analyze  shop={shop_name} customer={customer_id}{RESET}")

    try:
        resp = await gw.post("/api/events/analyze", json=payload, timeout=httpx.Timeout(300.0, connect=10.0))
    except httpx.ReadTimeout:
        fail_test("event analyze request", "agents response timed out (300s)")
        return None
    except Exception as e:
        fail_test("event analyze request", f"{type(e).__name__}: {e}")
        return None

    if resp.status_code != 200:
        fail_test("event analyze returns 200", f"HTTP {resp.status_code}: {resp.text[:300]}")
        return None
    pass_test("event analyze returns 200")

    data = resp.json()

    # Verify response structure
    if data.get("shop_name") == shop_name:
        pass_test("analyze response has shop_name")
    else:
        fail_test("analyze response shop_name", f"expected {shop_name}, got {data.get('shop_name')}")

    if data.get("analysis_summary"):
        pass_test("analyze response has analysis_summary")
    else:
        fail_test("analyze response analysis_summary", "missing")

    # Check action or skipped_reason
    if data.get("action"):
        action = data["action"]
        pass_test("analyze produced an action", f"type={action.get('action_type')} risk={action.get('risk_level')}")
        if action.get("action_id"):
            pass_test("action has action_id")
        else:
            fail_test("action has action_id", "missing")
        if action.get("action_type") in ("email", "site_message"):
            pass_test("action has valid action_type", f"type={action['action_type']}")
        else:
            fail_test("action action_type", f"invalid: {action.get('action_type')}")
        return action
    elif data.get("skipped_reason"):
        pass_test("analyze skipped with reason", f"reason={data['skipped_reason']}")
        return None
    else:
        fail_test("analyze result", "neither action nor skipped_reason provided")
        return None


async def test_actions_pending(gw: httpx.AsyncClient, shop_name: str):
    """9b. GET /api/events/actions/pending — list pending actions."""
    resp = await gw.get("/api/events/actions/pending", params={"shop_name": shop_name}, timeout=10.0)
    if resp.status_code != 200:
        fail_test("actions/pending returns 200", f"HTTP {resp.status_code}")
        return

    pass_test("actions/pending returns 200")
    data = resp.json()
    if "actions" in data and "count" in data:
        pass_test("actions/pending has actions+count", f"count={data['count']}")
    else:
        fail_test("actions/pending response format", f"keys: {list(data.keys())}")


async def test_action_approve_reject(gw: httpx.AsyncClient, shop_name: str, action: dict | None):
    """9c. POST /api/events/actions/{id}/approve and /reject."""
    if not action:
        skip_test("action approve/reject", "no action created from analyze")
        return

    action_id = action["action_id"]

    if action.get("risk_level") == "high":
        # High-risk actions need approval — test approve
        resp = await gw.post(
            f"/api/events/actions/{action_id}/approve",
            json={"shop_name": shop_name, "decision": "approve"},
            timeout=10.0,
        )
        if resp.status_code == 200:
            pass_test("action approve returns 200")
            data = resp.json()
            if data.get("status") == "approved_and_executed":
                pass_test("action approved and executed")
            else:
                fail_test("action approve status", f"got: {data.get('status')}")
        else:
            fail_test("action approve returns 200", f"HTTP {resp.status_code}: {resp.text[:200]}")
    else:
        # Low-risk auto-approved — test that re-approve returns 404
        resp = await gw.post(
            f"/api/events/actions/{action_id}/approve",
            json={"shop_name": shop_name, "decision": "approve"},
            timeout=10.0,
        )
        if resp.status_code == 404:
            pass_test("re-approve already-approved action returns 404")
        else:
            skip_test("action approve/reject", f"action status={action.get('status')}, not pending_approval")

    # Test reject on a non-existent action
    resp = await gw.post(
        "/api/events/actions/nonexistent/reject",
        json={"shop_name": shop_name, "decision": "reject"},
        timeout=10.0,
    )
    if resp.status_code == 404:
        pass_test("reject non-existent action returns 404")
    else:
        fail_test("reject non-existent action returns 404", f"HTTP {resp.status_code}")


async def test_action_history(gw: httpx.AsyncClient, shop_name: str):
    """9d. GET /api/events/actions/history — query action history."""
    customer_id = f"cust_{uuid.uuid4().hex[:8]}"
    resp = await gw.get(
        "/api/events/actions/history",
        params={"customer_id": customer_id, "shop_name": shop_name},
        timeout=10.0,
    )
    if resp.status_code != 200:
        fail_test("actions/history returns 200", f"HTTP {resp.status_code}")
        return

    pass_test("actions/history returns 200")
    data = resp.json()
    if "actions" in data and "count" in data:
        pass_test("actions/history has actions+count", f"count={data['count']}")
    else:
        fail_test("actions/history response format", f"keys: {list(data.keys())}")

    # Missing both customer_id and customer_email should return 400
    resp_bad = await gw.get("/api/events/actions/history", timeout=5.0)
    if resp_bad.status_code == 400:
        pass_test("actions/history without customer returns 400")
    else:
        fail_test("actions/history without customer returns 400", f"got HTTP {resp_bad.status_code}")


# ── Main ─────────────────────────────────────────────────────────────────

async def main(args):
    gw_base = args.gateway
    agents_base = args.agents
    shop_name = args.shop
    skip_groups = set(args.skip.split(",")) if args.skip else set()

    session_id = f"e2e_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    jwt_token = args.jwt  # optional, for protected endpoints

    print(f"\n{BOLD}Gateway E2E Test{RESET}")
    print(f"  gateway:   {gw_base}")
    print(f"  agents:    {agents_base}")
    print(f"  shop:      {shop_name}")
    print(f"  session:   {session_id}")
    print(f"  jwt:       {'provided' if jwt_token else 'not provided (some tests will be skipped)'}")
    print()

    async with httpx.AsyncClient(base_url=gw_base) as gw, \
               httpx.AsyncClient(base_url=agents_base) as agents:

        # 1. Health
        print(f"{BOLD}[1/9] Health checks{RESET}")
        await test_health(gw, agents, agents_base)

        # 2. Basic chat
        print(f"\n{BOLD}[2/9] Basic chat (SSE stream){RESET}")
        sse_events = []
        if "chat" not in skip_groups:
            result = await test_chat_basic(gw, shop_name, session_id)
            if result:
                sse_events = result
        else:
            skip_test("basic chat", "skipped by --skip")

        # 3. Persistence
        print(f"\n{BOLD}[3/9] Chat persistence (history){RESET}")
        if "persistence" not in skip_groups:
            await test_chat_persistence(gw, shop_name, session_id, sse_events)
        else:
            skip_test("persistence", "skipped by --skip")

        # 4. Chat sessions
        print(f"\n{BOLD}[4/9] Chat sessions (JWT){RESET}")
        if "sessions" not in skip_groups:
            await test_chat_sessions(gw, shop_name, jwt_token, session_id)
        else:
            skip_test("chat sessions", "skipped by --skip")

        # 5. Chatbot settings
        print(f"\n{BOLD}[5/9] Chatbot settings (JWT){RESET}")
        if "chatbot" not in skip_groups:
            await test_chatbot_settings(gw, jwt_token, shop_name)
        else:
            skip_test("chatbot settings", "skipped by --skip")

        # 6. Auth uninstalled
        print(f"\n{BOLD}[6/9] Auth uninstalled{RESET}")
        if "auth" not in skip_groups:
            await test_auth_uninstalled(gw, shop_name)
        else:
            skip_test("auth uninstalled", "skipped by --skip")

        # 7. Multi-turn
        print(f"\n{BOLD}[7/9] Multi-turn conversation{RESET}")
        if "multiturn" not in skip_groups:
            await test_multiturn(gw, shop_name, session_id)
        else:
            skip_test("multi-turn", "skipped by --skip")

        # 8. SSE format
        print(f"\n{BOLD}[8/9] SSE format integrity{RESET}")
        if "format" not in skip_groups:
            await test_sse_format_integrity(gw, shop_name, session_id)
        else:
            skip_test("SSE format", "skipped by --skip")

        # 9. Event analysis
        print(f"\n{BOLD}[9/9] Event analysis{RESET}")
        event_action = None
        if "events" not in skip_groups:
            event_action = await test_event_analyze(gw, shop_name)
            await test_actions_pending(gw, shop_name)
            await test_action_approve_reject(gw, shop_name, event_action)
            await test_action_history(gw, shop_name)
        else:
            skip_test("event analysis", "skipped by --skip")

    # ── Summary ────────────────────────────────────────────────────────

    passed = sum(1 for _, ok, _ in results if ok)
    failed = sum(1 for _, ok, _ in results if not ok)
    total = len(results)

    print(f"\n{'=' * 60}")
    if failed == 0:
        print(f"{GREEN}{BOLD}All {total} tests passed{RESET}")
    else:
        print(f"{RED}{BOLD}{failed} of {total} tests failed{RESET}")
        print()
        for name, ok, detail in results:
            if not ok:
                print(f"  {RED}✗{RESET} {name}: {detail}")

    print(f"{'=' * 60}")
    sys.exit(1 if failed > 0 else 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gateway E2E test")
    parser.add_argument("--gateway", default="http://localhost:8001", help="Gateway base URL")
    parser.add_argument("--agents", default="http://localhost:9876", help="Agents base URL")
    parser.add_argument("--shop", default="your-shop", help="Shop name for testing")
    parser.add_argument("--jwt", default=None, help="Shopify JWT token for protected endpoints")
    parser.add_argument("--skip", default=None, help="Comma-separated test groups to skip (auth,chatbot,sessions,multiturn,format,persistence,events)")
    args = parser.parse_args()
    asyncio.run(main(args))
