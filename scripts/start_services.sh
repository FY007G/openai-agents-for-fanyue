#!/usr/bin/env bash
# Start infrastructure services (Elasticsearch, Redis) via Docker.
# Usage: ./scripts/start_services.sh [--detach]

set -euo pipefail

DETACH=""
if [[ "${1:-}" == "--detach" ]]; then
    DETACH="-d"
fi

echo "==> Starting infrastructure services..."

# --- Redis ---
if docker ps --format '{{.Names}}' | grep -q '^ai-chatbot-redis$'; then
    echo "Redis already running (ai-chatbot-redis)"
else
    echo "Starting Redis..."
    docker run $DETACH --name ai-chatbot-redis \
        -p 6379:6379 \
        --restart unless-stopped \
        redis:7-alpine
    echo "Redis started on localhost:6379"
fi

# --- Elasticsearch ---
if docker ps --format '{{.Names}}' | grep -q '^ai-chatbot-es$'; then
    echo "Elasticsearch already running (ai-chatbot-es)"
else
    echo "Starting Elasticsearch..."
    docker run $DETACH --name ai-chatbot-es \
        -p 9200:9200 \
        -e "discovery.type=single-node" \
        -e "xpack.security.enabled=false" \
        -e "ES_JAVA_OPTS=-Xms512m -Xmx512m" \
        --restart unless-stopped \
        elasticsearch:8.12.0
    echo "Elasticsearch started on localhost:9200 (security disabled)"
fi

echo ""
echo "==> All infrastructure services ready."
echo "    Redis:      localhost:6379"
echo "    Elasticsearch: localhost:9200"
