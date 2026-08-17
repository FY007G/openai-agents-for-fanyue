#!/usr/bin/env bash
# Stop and remove infrastructure Docker containers.
# Usage: ./scripts/stop_services.sh [--clean]  (--clean also removes volumes)

set -euo pipefail

CLEAN=false
if [[ "${1:-}" == "--clean" ]]; then
    CLEAN=true
fi

echo "==> Stopping infrastructure services..."

for name in ai-chatbot-redis ai-chatbot-es; do
    if docker ps -a --format '{{.Names}}' | grep -q "^${name}$"; then
        echo "Stopping ${name}..."
        docker stop "$name" >/dev/null
        docker rm "$name" >/dev/null
        if $CLEAN; then
            echo "Removing volumes for ${name}..."
            docker volume prune -f >/dev/null 2>&1 || true
        fi
        echo "${name} stopped and removed"
    else
        echo "${name} not found (already stopped)"
    fi
done

echo "==> Done."
