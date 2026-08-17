#!/usr/bin/env bash
# Wait for services to be healthy before starting the app.
# Usage: ./scripts/healthcheck.sh [timeout_seconds]
# Returns 0 when all services are ready, 1 on timeout.

set -euo pipefail

TIMEOUT="${1:-30}"
ES_URL="${ES_HOST:-http://localhost:9200}"
REDIS_HOST="${REDIS_HOST:-localhost}"
REDIS_PORT="${REDIS_PORT:-6379}"
REDIS_PASSWORD="${REDIS_PASSWORD:-}"

echo "==> Waiting for services (timeout=${TIMEOUT}s)..."

# --- Elasticsearch ---
echo -n "    Elasticsearch ($ES_URL)... "
elapsed=0
until curl -sf "$ES_URL/_cluster/health" >/dev/null 2>&1; do
    if [[ $elapsed -ge $TIMEOUT ]]; then
        echo "TIMEOUT"
        exit 1
    fi
    sleep 1
    elapsed=$((elapsed + 1))
done
echo "OK"

# --- Redis ---
echo -n "    Redis... "
elapsed=0
until docker exec ai-chatbot-redis redis-cli ping 2>/dev/null | grep -q PONG; do
    if [[ $elapsed -ge $TIMEOUT ]]; then
        echo "TIMEOUT"
        exit 1
    fi
    sleep 1
    elapsed=$((elapsed + 1))
done
echo "OK"

echo "==> All services healthy."
