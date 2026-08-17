#!/usr/bin/env bash
# Minimal raw stream test — dumps SSE output exactly as the server sends it.
#
# Usage:
#   ./scripts/raw_stream_test.sh -n <shop_name> "your message"
#   ./scripts/raw_stream_test.sh -s <shop_domain> -e dev "your message"

set -euo pipefail

SHOPS_FILE="$(cd "$(dirname "$0")" && pwd)/shops.json"
SHOP_NAME=""
SHOP_DOMAIN=""
ENV=""
ENV_EXPLICIT=false
LANG="en"
SESSION_ID="test_raw_$(date +%s)"
CUSTOMER_ID=""
CUSTOMER_EMAIL=""
MESSAGE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    -n|--name)    SHOP_NAME="$2"; shift 2 ;;
    -e|--env)     ENV="$2"; ENV_EXPLICIT=true; shift 2 ;;
    -s|--shop)    SHOP_DOMAIN="$2"; shift 2 ;;
    -l|--lang)    LANG="$2"; shift 2 ;;
    -i|--session) SESSION_ID="$2"; shift 2 ;;
    -c|--cid)     CUSTOMER_ID="$2"; shift 2 ;;
    -m|--email)   CUSTOMER_EMAIL="$2"; shift 2 ;;
    *)            MESSAGE="$1"; shift ;;
  esac
done

[[ -z "$MESSAGE" ]] && { echo "Usage: $0 [-n shop_name] <message>"; exit 1; }

# Resolve shop config
if [[ -n "$SHOP_NAME" ]] && [[ -f "$SHOPS_FILE" ]] && command -v jq &>/dev/null; then
  [[ -z "$SHOP_DOMAIN" ]] && SHOP_DOMAIN=$(jq -r --arg n "$SHOP_NAME" '.shops[$n].shop_domain // empty' "$SHOPS_FILE")
  [[ "$ENV_EXPLICIT" == "false" ]] && ENV=$(jq -r --arg n "$SHOP_NAME" '.shops[$n].env // "local"' "$SHOPS_FILE")
  [[ "$ENV_EXPLICIT" == "false" ]] && BASE_OVERRIDE=$(jq -r --arg n "$SHOP_NAME" '.shops[$n].base_url // empty' "$SHOPS_FILE")
fi

# Resolve base URL
if [[ -n "${BASE_OVERRIDE:-}" ]]; then
  BASE_URL="$BASE_OVERRIDE"
elif [[ -n "${ENV:-}" ]]; then
  case "$ENV" in
    local)   BASE_URL="http://localhost:9876" ;;
    dev)     BASE_URL="http://your-test-server:9876" ;;
    staging) BASE_URL="http://your-test-server:9876" ;;
    prod)    BASE_URL="http://your-prod-server:9876" ;;
    *)       BASE_URL="$ENV" ;;
  esac
else
  BASE_URL="http://localhost:9876"
fi

if [[ -n "$SHOP_DOMAIN" ]]; then
  SHOP_ID="${SHOP_DOMAIN%.myshopify.com}"
elif [[ -n "$SHOP_NAME" ]]; then
  SHOP_ID="$SHOP_NAME"
else
  SHOP_ID=""
fi

PAYLOAD=$(jq -n \
  --arg msg "$MESSAGE" \
  --arg sid "$SESSION_ID" \
  --arg shop "$SHOP_ID" \
  --arg lang "$LANG" \
  --arg cid "${CUSTOMER_ID:-test_customer}" \
  --arg email "${CUSTOMER_EMAIL:-test@test.com}" \
  '{message: $msg, session_id: $sid, shop_name: $shop, language: $lang, customer_id: $cid, customer_email: $email}')

echo "POST $BASE_URL/chat"
echo "Payload: $PAYLOAD"
echo "---"

curl -s -N -X POST "$BASE_URL/chat" \
  -H 'Content-Type: application/json' \
  -H 'Accept: text/event-stream' \
  -d "$PAYLOAD" | python3 -c "
import sys, json, re
for line in sys.stdin:
    # Decode JSON unicode escapes (handles surrogate pairs correctly)
    m = re.match(r'^(data:\s*)(\{.*\}|\".*\")(.*)$', line.rstrip('\n'))
    if m:
        prefix, payload, rest = m.groups()
        decoded = json.loads(payload)
        sys.stdout.write(prefix + (decoded if isinstance(decoded, str) else json.dumps(decoded, ensure_ascii=False)) + rest + '\n')
    else:
        sys.stdout.write(line)
    sys.stdout.flush()
"
