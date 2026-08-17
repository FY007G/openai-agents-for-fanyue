# 3-Class Intent Router with Off-Topic Short-Circuit

## Context

Off-topic queries (chitchat, general Q&A, info probing) default to SalesAgent, causing:
1. **Token waste**: full Agent pipeline + entire session history sent to LLM for irrelevant input
2. **Context pollution**: off-topic conversations accumulate in SQLiteSession, degrading SalesAgent/ServiceAgent quality

Solution: regex-first high-precision filter + LLM 3-class classifier for unmatched queries + off-topic short-circuit that bypasses the Agent pipeline and session persistence entirely.

## Architecture

```
User Input
  ├─ regex match (shopping/service) → existing agent pipeline (unchanged)
  └─ regex no match
       └─ LLM single-call: classify + generate off_topic response
            ├─ shopping  → SalesAgent pipeline
            ├─ service   → ServiceAgent pipeline
            └─ off_topic (confidence ≥ 0.85, no prior context)
                 → return LLM-generated redirect directly (no Agent, no session write)
```

**Key optimization**: LLM classifier and off-topic responder are ONE call, not two. The LLM outputs `{"intent": ..., "confidence": ..., "response": ...}`. For shopping/service, `response` is discarded. For off_topic, `response` is used directly.

## File Changes

### 1. `src/agents/router.py` — Core: add `off_topic` intent + LLM classifier

- `RouterResult.intent`: change `Literal["shopping", "service"]` → `Literal["shopping", "service", "off_topic"]`
- Add field: `RouterResult.off_topic_response: str | None = None`
- Keep `route()` method unchanged (regex-only, synchronous) — existing tests pass as-is
- Add async `route_with_llm(message, shop_persona, reply_lang)` method:
  1. Call `self.route(message)` first (regex check)
  2. If regex matches with confidence >= 0.9 → return immediately, no LLM call
  3. If regex no match → call `_classify_with_llm()`
  4. Parse LLM JSON response
  5. If off_topic + confidence >= 0.85 → return with `off_topic_response`
  6. If off_topic + confidence < 0.85 → fallback to shopping (safe default)
  7. If shopping/service → return with LLM's confidence
- Add `_classify_with_llm(message, shop_persona, reply_lang)` helper:
  - Uses `litellm.acompletion` directly (same pattern as `_litellm_translate` in `src/clients.py:59-81`)
  - `model=config.ROUTER_LLM_MODEL`, `max_tokens=200`, `temperature=0.0`
  - System prompt includes: 3-class definition, asymmetric bias ("prefer shopping over off_topic"), off_topic response pattern (reuse `ROLE_BOUNDARY_BLOCK`'s 3-step: acknowledge → soft decline → bridge)
  - Output: `{"intent": "...", "confidence": 0.0-1.0, "response": "..."}`
  - Try/except with fallback: on LLM failure or JSON parse error, return `RouterResult(intent="shopping", confidence=0.5)`

### 2. `src/config.py` — Add router LLM config

```python
ROUTER_LLM_MODEL: str = os.getenv("ROUTER_LLM_MODEL", GEMINI_ROUTER_MODEL)
ROUTER_LLM_API_KEY: str = os.getenv("ROUTER_LLM_API_KEY", AGENT_API_KEY)
ROUTER_LLM_API_BASE: str = os.getenv("ROUTER_LLM_API_BASE", AGENT_API_BASE)
ROUTER_LLM_OFF_TOPIC_CONFIDENCE: float = float(os.getenv("ROUTER_LLM_OFF_TOPIC_CONFIDENCE", "0.85"))
```

Reuses existing `GEMINI_ROUTER_MODEL` as default. Inherits same API key/base as main agent, but can be overridden for a cheaper model.

### 3. `src/api/app.py` — Restructure `/chat` endpoint

**Change the `chat()` function flow:**

Before (simplified):
```
load session → if no session: router.route() → select agent → run pipeline
               if session: reuse saved agent → run pipeline
```

After:
```
load session → router.route_with_llm() (ALWAYS, not just first turn)
             → if off_topic AND NOT has_prior_context:
                  return off-topic response directly (no Agent, no session write)
             → if off_topic AND has_prior_context:
                  fall through to current Agent
             → if no session:
                  select agent from Router result (shopping→SalesAgent, service→ServiceAgent)
             → if session + stage=greeting:
                  switch to routed Agent if different (corrects first-turn misrouting)
             → if session + stage≠greeting:
                  ignore Router's shopping/service result, fall through to current Agent
             → run Agent pipeline (unchanged)
```

**`has_prior_context` check**: True when session exists AND (`conversation_stage != "greeting"` OR `current_product_id` is set OR `cart_items` is non-empty). This prevents mid-shopping off-topic from being short-circuited.

**Off-topic SSE response**: emit single `message` event + `done` event. No `text` token-by-token streaming needed (response is ~50 tokens).

**Session write**: off-topic path completely bypasses `Runner.run_streamed` and `_save_session`. No items written to SQLiteSession.

**Subsequent turns logic**: The router's classification is respected on every turn, with conditions:

| Condition | Action |
|-----------|--------|
| off_topic + no prior context | Short-circuit → return redirect response |
| off_topic + has prior context | Fall through to current Agent (it handles off-topic in its routine) |
| shopping/service + no session (first turn) | Select agent based on Router result |
| shopping/service + session exists + stage=greeting | Switch to routed Agent (corrects first-turn misrouting without state loss) |
| shopping/service + session exists + stage≠greeting | Fall through to current Agent (Agent LLM decides handoff vs as_tool — more accurate than Router's coarse classification) |

### 4. `tests/test_router.py` — Add tests

- `test_route_with_llm_regex_match_no_llm_call`: regex match returns immediately without LLM call (mock litellm, verify not called)
- `test_route_with_llm_no_match_calls_llm`: regex miss triggers LLM call
- `test_route_with_llm_off_topic_high_confidence`: LLM returns off_topic with confidence 0.9 → RouterResult(intent="off_topic", off_topic_response="...")
- `test_route_with_llm_off_topic_low_confidence_fallback`: LLM returns off_topic with confidence 0.7 → fallback to shopping
- `test_route_with_llm_failure_fallback`: LLM call fails or returns invalid JSON → fallback to shopping, confidence 0.5
- `test_route_with_llm_service_classification`: LLM returns service → RouterResult(intent="service")
- Update `test_no_match_defaults_shopping`: verify LLM is called but the fallback works
- Keep all existing regex-only tests unchanged

## Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| LLM calls for off-topic | Single call (classify + respond) | 2 calls = 2x latency for no benefit |
| Session persistence for off-topic | None | Core fix for context pollution |
| Off-topic detection on subsequent turns | Yes, but guarded by `has_prior_context` | Mid-shopping off-topic should go through SalesAgent |
| Off-topic confidence threshold | 0.85 | Asymmetric: prefer false negative (routing chitchat to SalesAgent) over false positive (losing a customer) |
| Off-topic regex patterns | Not added in v1 | Regex's job is positive identification; LLM handles the residue. Adding off-topic regex risks misrouting shopping queries |
| Off-topic response streaming | Single `message` event | Response is ~50 tokens, no perceptible streaming benefit |
| Off-topic response visibility | Written to frontend chat UI | User sees the redirect, doesn't feel ignored |
| LLM classifier failure handling | Fallback to SalesAgent | Safe default, no lost customers |

## Verification

1. **Unit tests**: `pytest tests/test_router.py` — all existing tests pass + new tests for LLM classifier
2. **Integration test**: Send off-topic messages ("what's the weather", "tell me a joke") → verify short-circuit response returned, no session items written
3. **Shopping query safety**: Send ambiguous shopping queries → verify they are NOT misclassified as off_topic
4. **Mid-shopping off-topic**: Start shopping conversation, then ask off-topic question → verify SalesAgent handles redirect (not short-circuited)
5. **Latency check**: Off-topic path should be ~100-300ms (single LLM call) vs ~2-5s (full Agent pipeline)
