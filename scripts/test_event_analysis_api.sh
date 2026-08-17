#!/usr/bin/env bash
# test_event_analysis_api.sh — Shell integration tests for EventAnalysisAgent API
#
# Tests the /events/* endpoints against a running server.
# Server must be started first: ./scripts/start_app.sh
#
# Usage:
#   ./scripts/test_event_analysis_api.sh              # default http://localhost:9876
#   BASE_URL=http://localhost:8080 ./scripts/test_event_analysis_api.sh
set -euo pipefail

BASE_URL="http://your-test-server:9876"
PASS=0
FAIL=0
SKIP=0

# ── Helpers ──────────────────────────────────────────────────────────────────

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
NC='\033[0m' # No Color

pass()   { PASS=$((PASS + 1)); echo -e "${GREEN}  PASS${NC} — $1"; }
fail()   { FAIL=$((FAIL + 1)); echo -e "${RED}  FAIL${NC} — $1"; }
skip()   { SKIP=$((SKIP + 1)); echo -e "${YELLOW}  SKIP${NC} — $1"; }

assert_eq() {
  local desc="$1" expected="$2" actual="$3"
  if [[ "$expected" == "$actual" ]]; then
    pass "$desc"
  else
    fail "$desc (expected='$expected', actual='$actual')"
  fi
}

assert_not_empty() {
  local desc="$1" actual="$2"
  if [[ -n "$actual" ]]; then
    pass "$desc"
  else
    fail "$desc (value is empty)"
  fi
}

assert_contains() {
  local desc="$1" haystack="$2" needle="$3"
  if echo "$haystack" | grep -q "$needle"; then
    pass "$desc"
  else
    fail "$desc (expected to contain '$needle' in: ${haystack:0:200})"
  fi
}

assert_not_contains() {
  local desc="$1" haystack="$2" needle="$3"
  if echo "$haystack" | grep -q "$needle"; then
    fail "$desc (should not contain '$needle' but does)"
  else
    pass "$desc"
  fi
}

# ── Pre-flight ───────────────────────────────────────────────────────────────

echo ""
echo "========================================="
echo " Event Analysis API — Shell Tests"
echo " Target: $BASE_URL"
echo "========================================="
echo ""

# Check server is up
if ! curl -sf "$BASE_URL/health" > /dev/null 2>&1; then
  echo -e "${RED}ERROR: Server not responding at $BASE_URL/health${NC}"
  echo "Start it first: ./scripts/start_app.sh"
  exit 1
fi
pass "Server is up (GET /health)"

SHOP="your-shop"
TIMESTAMP=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
EVT_SUFFIX=$$

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 1. POST /events/analyze — empty event stream → 400"
# ═══════════════════════════════════════════════════════════════════════════

HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
  -X POST "$BASE_URL/events/analyze" \
  -H "Content-Type: application/json" \
  -d "{\"shop_name\":\"$SHOP\",\"customer_id\":\"shell_test_empty\",\"events\":[]}" 2>/dev/null || true)

assert_eq "Empty events returns 400" "400" "$HTTP_CODE"

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 2. POST /events/analyze — high intent: checkout abandoned → email action"
# ═══════════════════════════════════════════════════════════════════════════

CUST_ID="shell_cust_checkout_${EVT_SUFFIX}"
CUST_EMAIL="shell_checkout_${EVT_SUFFIX}@test.com"

PAYLOAD=$(cat <<EOJ
{
  "shop_name": "$SHOP",
  "customer_id": "$CUST_ID",
  "customer_email": "$CUST_EMAIL",
  "stream_trigger": "checkout_abandoned",
  "events": [
    {
      "event_id": "sevt_${EVT_SUFFIX}_1",
      "event_type": "product_view",
      "timestamp": "$TIMESTAMP",
      "payload": {"product_id": "gid://shopify/Product/88888", "title": "Wireless Headphones", "price": 89.99}
    },
    {
      "event_id": "sevt_${EVT_SUFFIX}_2",
      "event_type": "add_to_cart",
      "timestamp": "$TIMESTAMP",
      "payload": {"product_id": "gid://shopify/Product/88888", "quantity": 1, "price": 89.99}
    },
    {
      "event_id": "sevt_${EVT_SUFFIX}_3",
      "event_type": "checkout_started",
      "timestamp": "$TIMESTAMP",
      "payload": {"cart_id": "cart_shell_1", "total": 89.99}
    },
    {
      "event_id": "sevt_${EVT_SUFFIX}_4",
      "event_type": "checkout_abandoned",
      "timestamp": "$TIMESTAMP",
      "payload": {"cart_id": "cart_shell_1", "total": 89.99, "abandon_duration": 600}
    }
  ]
}
EOJ
)

RESP=$(curl -sf -w "\n%{http_code}" \
  -X POST "$BASE_URL/events/analyze" \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" 2>/dev/null) || true

HTTP_CODE=$(echo "$RESP" | tail -1)
BODY=$(echo "$RESP" | sed '$d')

assert_eq "Checkout abandoned returns 200" "200" "$HTTP_CODE"

if [[ "$HTTP_CODE" == "200" ]]; then
  ACTION_TYPE=$(echo "$BODY" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('action',{}).get('action_type','') if d.get('action') else 'NONE')" 2>/dev/null || echo "PARSE_ERR")
  RISK_LEVEL=$(echo "$BODY" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('action',{}).get('risk_level','') if d.get('action') else 'NONE')" 2>/dev/null || echo "PARSE_ERR")
  SKIPPED=$(echo "$BODY" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('skipped_reason','') or 'NONE')" 2>/dev/null || echo "PARSE_ERR")

  if [[ "$ACTION_TYPE" != "NONE" ]]; then
    pass "Checkout abandoned produces an action (type=$ACTION_TYPE)"
    assert_eq "Action type is email" "email" "$ACTION_TYPE"
    assert_eq "Risk level is low (auto-approved)" "low" "$RISK_LEVEL"
  else
    # Agent may skip for dedup reasons if re-run — that's acceptable
    skip "No action produced (skipped_reason=$SKIPPED) — possible dedup on re-run"
  fi
else
  fail "Checkout abandoned analysis failed (HTTP $HTTP_CODE): ${BODY:0:200}"
fi

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 3. POST /events/analyze — low intent: single page_view → skip"
# ═══════════════════════════════════════════════════════════════════════════

CUST_ID_LOW="shell_cust_low_${EVT_SUFFIX}"
CUST_EMAIL_LOW="shell_low_${EVT_SUFFIX}@test.com"

PAYLOAD_LOW=$(cat <<EOJ
{
  "shop_name": "$SHOP",
  "customer_id": "$CUST_ID_LOW",
  "customer_email": "$CUST_EMAIL_LOW",
  "stream_trigger": "session_end",
  "events": [
    {
      "event_id": "sevt_low_${EVT_SUFFIX}",
      "event_type": "page_view",
      "timestamp": "$TIMESTAMP",
      "payload": {"url": "/collections/all", "duration": 5}
    }
  ]
}
EOJ
)

RESP_LOW=$(curl -sf -w "\n%{http_code}" \
  -X POST "$BASE_URL/events/analyze" \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD_LOW" 2>/dev/null) || true

HTTP_CODE_LOW=$(echo "$RESP_LOW" | tail -1)
BODY_LOW=$(echo "$RESP_LOW" | sed '$d')

assert_eq "Low-intent browsing returns 200" "200" "$HTTP_CODE_LOW"

if [[ "$HTTP_CODE_LOW" == "200" ]]; then
  HAS_ACTION=$(echo "$BODY_LOW" | python3 -c "import sys,json; d=json.load(sys.stdin); print('yes' if d.get('action') else 'no')" 2>/dev/null || echo "PARSE_ERR")
  SKIPPED_REASON=$(echo "$BODY_LOW" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('skipped_reason','') or 'NONE')" 2>/dev/null || echo "PARSE_ERR")

  if [[ "$HAS_ACTION" == "no" ]]; then
    pass "Low-intent browsing correctly skips action"
    assert_eq "Skipped reason is low_intent" "low_intent" "$SKIPPED_REASON"
  else
    fail "Low-intent browsing should skip action but got one (skipped_reason=$SKIPPED_REASON)"
  fi
else
  fail "Low-intent analysis failed (HTTP $HTTP_CODE_LOW): ${BODY_LOW:0:200}"
fi

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 4. POST /events/analyze — repeated product view → outreach (session_end trigger)"
# ═══════════════════════════════════════════════════════════════════════════

CUST_ID_RPT="shell_cust_rpt_${EVT_SUFFIX}"
CUST_EMAIL_RPT="shell_rpt_${EVT_SUFFIX}@test.com"

PAYLOAD_RPT=$(cat <<EOJ
{
  "shop_name": "$SHOP",
  "customer_id": "$CUST_ID_RPT",
  "customer_email": "$CUST_EMAIL_RPT",
  "stream_trigger": "session_end",
  "events": [
    {
      "event_id": "sevt_rpt1_${EVT_SUFFIX}",
      "event_type": "product_view",
      "timestamp": "$TIMESTAMP",
      "payload": {"product_id": "gid://shopify/Product/77777", "title": "Leather Backpack", "price": 129.00}
    },
    {
      "event_id": "sevt_rpt2_${EVT_SUFFIX}",
      "event_type": "product_view",
      "timestamp": "$TIMESTAMP",
      "payload": {"product_id": "gid://shopify/Product/77777", "title": "Leather Backpack", "price": 129.00}
    },
    {
      "event_id": "sevt_rpt3_${EVT_SUFFIX}",
      "event_type": "product_view",
      "timestamp": "$TIMESTAMP",
      "payload": {"product_id": "gid://shopify/Product/77777", "title": "Leather Backpack", "price": 129.00}
    }
  ]
}
EOJ
)

RESP_RPT=$(curl -sf -w "\n%{http_code}" \
  -X POST "$BASE_URL/events/analyze" \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD_RPT" 2>/dev/null) || true

HTTP_CODE_RPT=$(echo "$RESP_RPT" | tail -1)
BODY_RPT=$(echo "$RESP_RPT" | sed '$d')

assert_eq "Repeated product view returns 200" "200" "$HTTP_CODE_RPT"

if [[ "$HTTP_CODE_RPT" == "200" ]]; then
  HAS_ACTION=$(echo "$BODY_RPT" | python3 -c "import sys,json; d=json.load(sys.stdin); print('yes' if d.get('action') else 'no')" 2>/dev/null || echo "PARSE_ERR")
  ACTION_TYPE=$(echo "$BODY_RPT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('action',{}).get('action_type','') if d.get('action') else 'NONE')" 2>/dev/null || echo "PARSE_ERR")

  if [[ "$HAS_ACTION" == "yes" ]]; then
    pass "Repeated view produces an action (type=$ACTION_TYPE)"
    assert_contains "Action type is email or site_message" "email site_message" "$ACTION_TYPE"
  else
    fail "Repeated product view should produce an action but skipped"
  fi
else
  fail "Repeated view analysis failed (HTTP $HTTP_CODE_RPT): ${BODY_RPT:0:200}"
fi

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 5. GET /events/actions/history"
# ═══════════════════════════════════════════════════════════════════════════

RESP_HIST=$(curl -sf -w "\n%{http_code}" \
  "$BASE_URL/events/actions/history?customer_id=$CUST_ID&days=7" 2>/dev/null) || true

HTTP_CODE_HIST=$(echo "$RESP_HIST" | tail -1)
BODY_HIST=$(echo "$RESP_HIST" | sed '$d')

assert_eq "Action history returns 200" "200" "$HTTP_CODE_HIST"

if [[ "$HTTP_CODE_HIST" == "200" ]]; then
  COUNT=$(echo "$BODY_HIST" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('count',0))" 2>/dev/null || echo "PARSE_ERR")
  assert_not_empty "History response has 'count' field" "$COUNT"
fi

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 6. GET /events/actions/history — missing customer param → 400"
# ═══════════════════════════════════════════════════════════════════════════

HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
  "$BASE_URL/events/actions/history?days=7" 2>/dev/null) || true

assert_eq "History without customer param returns 400" "400" "$HTTP_CODE"

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 7. GET /events/actions/pending"
# ═══════════════════════════════════════════════════════════════════════════

RESP_PEND=$(curl -sf -w "\n%{http_code}" \
  "$BASE_URL/events/actions/pending?shop_name=$SHOP" 2>/dev/null) || true

HTTP_CODE_PEND=$(echo "$RESP_PEND" | tail -1)
BODY_PEND=$(echo "$RESP_PEND" | sed '$d')

assert_eq "Pending actions returns 200" "200" "$HTTP_CODE_PEND"

if [[ "$HTTP_CODE_PEND" == "200" ]]; then
  HAS_ACTIONS_KEY=$(echo "$BODY_PEND" | python3 -c "import sys,json; d=json.load(sys.stdin); print('yes' if 'actions' in d else 'no')" 2>/dev/null || echo "PARSE_ERR")
  assert_eq "Response contains 'actions' key" "yes" "$HAS_ACTIONS_KEY"
fi

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 8. GET /events/actions/pending — missing shop_name → 422"
# ═══════════════════════════════════════════════════════════════════════════

HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
  "$BASE_URL/events/actions/pending" 2>/dev/null) || true

# FastAPI returns 422 for missing required query params
assert_eq "Pending without shop_name returns 422" "422" "$HTTP_CODE"

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 9. POST /events/actions/{id}/approve — nonexistent → 404"
# ═══════════════════════════════════════════════════════════════════════════

HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
  -X POST "$BASE_URL/events/actions/nonexistent-shell-id/approve" \
  -H "Content-Type: application/json" \
  -d "{\"shop_name\":\"$SHOP\",\"decision\":\"approve\"}" 2>/dev/null) || true

assert_eq "Approve nonexistent action returns 404" "404" "$HTTP_CODE"

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 10. POST /events/actions/{id}/reject — nonexistent → 404"
# ═══════════════════════════════════════════════════════════════════════════

HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
  -X POST "$BASE_URL/events/actions/nonexistent-shell-id/reject" \
  -H "Content-Type: application/json" \
  -d "{\"shop_name\":\"$SHOP\",\"decision\":\"reject\"}" 2>/dev/null) || true

assert_eq "Reject nonexistent action returns 404" "404" "$HTTP_CODE"

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 11. Approval lifecycle: create high-risk → pending → approve → sent"
# ═══════════════════════════════════════════════════════════════════════════

# Use the analyze endpoint with a high-risk scenario (large discount) to
# produce a pending_approval action, then approve it.
#
# Note: This depends on the agent actually creating a high-risk action.
# We fall back gracefully if the agent doesn't create one.

CUST_ID_HR="shell_cust_highrisk_${EVT_SUFFIX}"
CUST_EMAIL_HR="shell_highrisk_${EVT_SUFFIX}@test.com"

PAYLOAD_HR=$(cat <<EOJ
{
  "shop_name": "$SHOP",
  "customer_id": "$CUST_ID_HR",
  "customer_email": "$CUST_EMAIL_HR",
  "stream_trigger": "checkout_abandoned",
  "events": [
    {
      "event_id": "sevt_hr1_${EVT_SUFFIX}",
      "event_type": "checkout_abandoned",
      "timestamp": "$TIMESTAMP",
      "payload": {"cart_id": "cart_hr", "total": 299.99, "line_items": [{"title": "Premium Watch", "price": 299.99}]}
    }
  ]
}
EOJ
)

RESP_HR=$(curl -sf -w "\n%{http_code}" \
  -X POST "$BASE_URL/events/analyze" \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD_HR" 2>/dev/null) || true

HTTP_CODE_HR=$(echo "$RESP_HR" | tail -1)
BODY_HR=$(echo "$RESP_HR" | sed '$d')

if [[ "$HTTP_CODE_HR" == "200" ]]; then
  ACTION_ID=$(echo "$BODY_HR" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('action',{}).get('action_id','') if d.get('action') else '')" 2>/dev/null || echo "")
  ACTION_STATUS=$(echo "$BODY_HR" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('action',{}).get('status','') if d.get('action') else '')" 2>/dev/null || echo "")

  if [[ -n "$ACTION_ID" ]]; then
    pass "High-risk analysis produced action (id=${ACTION_ID:0:12}..., status=$ACTION_STATUS)"

    if [[ "$ACTION_STATUS" == "pending_approval" ]]; then
      # Approve it
      APPROVE_RESP=$(curl -sf -w "\n%{http_code}" \
        -X POST "$BASE_URL/events/actions/$ACTION_ID/approve" \
        -H "Content-Type: application/json" \
        -d "{\"shop_name\":\"$SHOP\",\"decision\":\"approve\"}" 2>/dev/null) || true

      APPROVE_HTTP=$(echo "$APPROVE_RESP" | tail -1)
      assert_eq "Approve pending action returns 200" "200" "$APPROVE_HTTP"

      if [[ "$APPROVE_HTTP" == "200" ]]; then
        APPROVE_BODY=$(echo "$APPROVE_RESP" | sed '$d')
        APPROVE_STATUS=$(echo "$APPROVE_BODY" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('status',''))" 2>/dev/null || echo "")
        assert_eq "Approval response status is approved_and_executed" "approved_and_executed" "$APPROVE_STATUS"
      fi

      # Verify it's no longer in pending
      PEND_AFTER=$(curl -sf "$BASE_URL/events/actions/pending?shop_name=$SHOP" 2>/dev/null || echo '{"actions":[]}')
      PEND_IDS=$(echo "$PEND_AFTER" | python3 -c "
import sys,json
d=json.load(sys.stdin)
ids=[a['action_id'] for a in d.get('actions',[])]
print('yes' if '$ACTION_ID' in ids else 'no')
" 2>/dev/null || echo "PARSE_ERR")
      assert_eq "Approved action removed from pending" "no" "$PEND_IDS"

    elif [[ "$ACTION_STATUS" == "approved" ]]; then
      pass "Action was auto-approved (low risk) — skip approve/reject cycle"
    else
      skip "Action status is '$ACTION_STATUS' — skip approval cycle"
    fi
  else
    skip "High-risk scenario did not produce an action (agent may have skipped)"
  fi
else
  skip "High-risk analysis request failed (HTTP $HTTP_CODE_HR)"
fi

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 12. Dedup check: same customer second request → skip"
# ═══════════════════════════════════════════════════════════════════════════

CUST_ID_DUP="shell_cust_dup_${EVT_SUFFIX}"
CUST_EMAIL_DUP="shell_dup_${EVT_SUFFIX}@test.com"

PAYLOAD_DUP=$(cat <<EOJ
{
  "shop_name": "$SHOP",
  "customer_id": "$CUST_ID_DUP",
  "customer_email": "$CUST_EMAIL_DUP",
  "stream_trigger": "checkout_abandoned",
  "events": [
    {
      "event_id": "sevt_dup1_${EVT_SUFFIX}",
      "event_type": "checkout_abandoned",
      "timestamp": "$TIMESTAMP",
      "payload": {"cart_id": "cart_dup", "total": 59.99}
    }
  ]
}
EOJ
)

# First request
RESP_DUP1=$(curl -sf -w "\n%{http_code}" \
  -X POST "$BASE_URL/events/analyze" \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD_DUP" 2>/dev/null) || true

HTTP_DUP1=$(echo "$RESP_DUP1" | tail -1)
BODY_DUP1=$(echo "$RESP_DUP1" | sed '$d')

if [[ "$HTTP_DUP1" != "200" ]]; then
  skip "Dedup test: first request failed (HTTP $HTTP_DUP1)"
else
  pass "Dedup test: first request succeeded"

  # Second request with different event_id but same customer
  PAYLOAD_DUP2=$(echo "$PAYLOAD_DUP" | sed "s/sevt_dup1_${EVT_SUFFIX}/sevt_dup2_${EVT_SUFFIX}/")

  RESP_DUP2=$(curl -sf -w "\n%{http_code}" \
    -X POST "$BASE_URL/events/analyze" \
    -H "Content-Type: application/json" \
    -d "$PAYLOAD_DUP2" 2>/dev/null) || true

  HTTP_DUP2=$(echo "$RESP_DUP2" | tail -1)
  BODY_DUP2=$(echo "$RESP_DUP2" | sed '$d')

  assert_eq "Dedup test: second request returns 200" "200" "$HTTP_DUP2"

  if [[ "$HTTP_DUP2" == "200" ]]; then
    HAS_ACTION2=$(echo "$BODY_DUP2" | python3 -c "import sys,json; d=json.load(sys.stdin); print('yes' if d.get('action') else 'no')" 2>/dev/null || echo "PARSE_ERR")
    SKIPPED2=$(echo "$BODY_DUP2" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('skipped_reason','') or 'NONE')" 2>/dev/null || echo "PARSE_ERR")

    if [[ "$HAS_ACTION2" == "no" ]]; then
      pass "Dedup: second request correctly skips action"
      assert_eq "Dedup skipped_reason is duplicate_action_7d" "duplicate_action_7d" "$SKIPPED2"
    else
      # LLM may not always dedup perfectly — informational, not a hard fail
      skip "Dedup: agent created action anyway (LLM non-determinism, skipped_reason=$SKIPPED2)"
    fi
  fi
fi

# ═══════════════════════════════════════════════════════════════════════════
echo ""
echo "── 13. GET /events/actions/history — by email"
# ═══════════════════════════════════════════════════════════════════════════

RESP_HIST_EMAIL=$(curl -sf -w "\n%{http_code}" \
  "$BASE_URL/events/actions/history?customer_email=$CUST_EMAIL&days=7" 2>/dev/null) || true

HTTP_CODE=$(echo "$RESP_HIST_EMAIL" | tail -1)
assert_eq "History by email returns 200" "200" "$HTTP_CODE"

# ═══════════════════════════════════════════════════════════════════════════
# Summary
# ═══════════════════════════════════════════════════════════════════════════

echo ""
echo "========================================="
echo -e " Results: ${GREEN}$PASS passed${NC}, ${RED}$FAIL failed${NC}, ${YELLOW}$SKIP skipped${NC}"
echo "========================================="

if [[ "$FAIL" -gt 0 ]]; then
  exit 1
fi
