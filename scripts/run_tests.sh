#!/usr/bin/env bash
# Run the full test suite.
# Usage: ./scripts/run_tests.sh [--unit|--integration|--e2e]
#   No args  → run all tests
#   --unit   → unit tests only (mocked, no external deps)
#   --integration → integration tests only (mocked clients)
#   --e2e    → end-to-end tests only (requires running server)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

# Activate venv if available
if [[ -d .venv ]]; then
    source .venv/bin/activate
fi

MARKER=""
case "${1:-}" in
    --unit)         MARKER="-m 'not e2e'";;
    --integration)  MARKER="-m 'integration'";;
    --e2e)          MARKER="-m 'e2e'";;
    *)              MARKER="";;
esac

echo "==> Running tests... (marker: ${MARKER:-all})"

if [[ -n "$MARKER" ]]; then
    eval python -m pytest tests/ "$MARKER" -v --tb=short
else
    python -m pytest tests/ -v --tb=short
fi
