#!/usr/bin/env bash
# Start the AI Sales Chatbot FastAPI server.

set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./scripts/start_app.sh [OPTIONS]

Start the AI Sales Chatbot FastAPI server.

Options:
  --dev    Enable auto-reload via uvicorn --reload
  --local  Load agent.env instead of develop.env / .env
  --help   Show this help message

Environment variables:
  ENV_FILE  Path to env file (overrides default lookup)
  HOST      Bind address (default: 0.0.0.0)
  PORT      Bind port (default: 9876)

Env file lookup order (unless --local or ENV_FILE is set):
  1. develop.env
  2. .env

Examples:
  ./scripts/start_app.sh                # Start with default env
  ./scripts/start_app.sh --dev          # Start with auto-reload
  ./scripts/start_app.sh --local        # Start with agent.env
  ./scripts/start_app.sh --dev --local  # Dev mode + agent.env
EOF
    exit 0
}

PYTHON_BIN="${PYTHON_BIN:-}"
if [[ -z "$PYTHON_BIN" ]]; then
    if command -v python3 >/dev/null 2>&1; then
        PYTHON_BIN="python3"
    else
        PYTHON_BIN="python"
    fi
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

# Parse flags
RELOAD_FLAG=""
_LOCAL_FLAG=""
for arg in "$@"; do
    case "$arg" in
        --dev)   RELOAD_FLAG="--reload" ;;
        --local) _LOCAL_FLAG=1 ;;
        --help)  usage ;;
        *)       echo "Error: unknown option '$arg'" >&2; usage >&2 ;;
    esac
done

# Load env file: --local → agent.env, else ENV_FILE if set, else develop.env if present, else .env
if [[ -n "$_LOCAL_FLAG" ]]; then
    _ENV_FILE="agent.env"
else
    _ENV_FILE="${ENV_FILE:-}"
    if [[ -z "$_ENV_FILE" ]]; then
        if [[ -f develop.env ]]; then
            _ENV_FILE="develop.env"
        elif [[ -f .env ]]; then
            _ENV_FILE=".env"
        fi
    fi
fi
if [[ -n "$_ENV_FILE" && -f "$_ENV_FILE" ]]; then
    set -a; source "$_ENV_FILE"; set +a
    export ENV_FILE="$_ENV_FILE"
    echo "==> Loaded env from ${_ENV_FILE}"
fi

HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-9876}"

if [[ -n "$RELOAD_FLAG" ]]; then
    echo "==> Dev mode: auto-reload enabled"
fi

# Kill any process already listening on PORT
EXISTING_PID="$(lsof -ti :${PORT} 2>/dev/null || true)"
if [[ -n "$EXISTING_PID" ]]; then
    echo "==> Port ${PORT} is in use by PID(s) ${EXISTING_PID}, killing..."
    kill $EXISTING_PID 2>/dev/null || true
    sleep 1
    # Force kill if still alive
    EXISTING_PID="$(lsof -ti :${PORT} 2>/dev/null || true)"
    if [[ -n "$EXISTING_PID" ]]; then
        echo "==> Process still alive, force killing..."
        kill -9 $EXISTING_PID 2>/dev/null || true
        sleep 1
    fi
    echo "==> Port ${PORT} freed"
fi

echo "==> Starting AI Sales Chatbot on ${HOST}:${PORT}"
echo "    API:  http://${HOST}:${PORT}"
echo "    Docs: http://${HOST}:${PORT}/docs"

exec "$PYTHON_BIN" -m uvicorn src.api.app:app \
    --host "$HOST" \
    --port "$PORT" \
    $RELOAD_FLAG
