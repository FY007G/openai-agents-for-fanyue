#!/bin/bash
# Kill the gateway uvicorn on port 8001 precisely, then verify port is free.
set -u
PID=$(ss -tlnp 2>/dev/null | grep ':8001 ' | grep -oP 'pid=\K[0-9]+' | head -n1)
if [ -n "${PID:-}" ]; then
  kill "$PID" 2>/dev/null
  echo "killed gateway pid=$PID"
  sleep 1
fi
if ss -tln 2>/dev/null | grep -q ':8001 '; then
  echo "PORT_STILL_BUSY"
else
  echo "PORT_FREE"
fi
