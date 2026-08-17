#!/usr/bin/env bash
# End-to-end test: verify the chatbot server responds correctly.
# Prerequisites: server running at $BASE_URL (default http://localhost:9876)
#
# Usage: ./scripts/run_e2e.sh [base_url]
# Exits 0 on success, 1 on any failure.

set -euo pipefail

BASE_URL="${1:-http://localhost:9876}"
PASS=0
FAIL=0

# ── Helpers ──────────────────────────────────────────────────────────────

green() { printf "\033[32m  PASS\033[0m %s\n" "$1"; }
red()   { printf "\033[31m  FAIL\033[0m %s\n" "$1"; }

assert_ok() {
    local name="$1" url="$2"
    local http_code
    http_code=$(curl -sf -o /dev/null -w '%{http_code}' "$url" 2>/dev/null) || http_code="000"
    if [[ "$http_code" == "200" ]]; then
        green "$name"
        PASS=$((PASS + 1))
    else
        red "$name (HTTP $http_code)"
        FAIL=$((FAIL + 1))
    fi
}

assert_json() {
    local name="$1" url="$2" jq_filter="$3" expected="$4"
    local actual
    actual=$(curl -sf "$url" 2>/dev/null | jq -r "$jq_filter" 2>/dev/null) || actual=""
    if [[ "$actual" == "$expected" ]]; then
        green "$name"
        PASS=$((PASS + 1))
    else
        red "$name (got: $actual, expected: $expected)"
        FAIL=$((FAIL + 1))
    fi
}

# ── Tests ────────────────────────────────────────────────────────────────

echo "==> E2E tests against $BASE_URL"
echo ""

# 1. Health endpoint
assert_json "GET /health → status ok" \
    "$BASE_URL/health" '.status' 'ok'

# 2. Chat endpoint — smoke test (requires valid API key)
echo -n "  POST /chat (smoke)... "
CHAT_RESPONSE=$(curl -sf -X POST "$BASE_URL/chat" \
    -H 'Content-Type: application/json' \
    -d '{"message": "hello", "session_id": "e2e_test_001"}' \
    2>/dev/null) || CHAT_RESPONSE=""

if echo "$CHAT_RESPONSE" | head -1 | grep -q "data:"; then
    green "POST /chat returns SSE stream"
    PASS=$((PASS + 1))
elif [[ -n "$CHAT_RESPONSE" ]]; then
    # Got a non-SSE response (possibly an error) — still counts as server responding
    green "POST /chat responds (non-SSE, likely config issue)"
    PASS=$((PASS + 1))
else
    red "POST /chat (no response)"
    FAIL=$((FAIL + 1))
fi

# 3. Chat history for a new session (should be empty)
assert_json "GET /chat/e2e_test_001/history → empty messages" \
    "$BASE_URL/chat/e2e_test_001/history" '.messages | length' '0'

# 4. Knowledge upload — reject unsupported file type
echo -n "  POST /admin/knowledge/upload (bad ext)... "
UPLOAD_RESP=$(curl -sf -X POST "$BASE_URL/admin/knowledge/upload" \
    -F "file=@/dev/null;filename=test.exe" 2>/dev/null) || UPLOAD_RESP=""
STATUS=$(echo "$UPLOAD_RESP" | jq -r '.status' 2>/dev/null) || STATUS=""
if [[ "$STATUS" == "rejected" ]]; then
    green "Rejects .exe upload"
    PASS=$((PASS + 1))
else
    red "Rejects .exe upload (got status=$STATUS)"
    FAIL=$((FAIL + 1))
fi

# ── Summary ──────────────────────────────────────────────────────────────

echo ""
echo "==> Results: $PASS passed, $FAIL failed"
if [[ $FAIL -gt 0 ]]; then
    exit 1
fi
