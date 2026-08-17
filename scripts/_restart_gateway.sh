#!/bin/bash
# 安全终止 8001 端口的旧 Gateway 进程（避免 pkill 匹配到 bash 自身）
PIDS=$(ss -tlnp 2>/dev/null | grep ':8001' | grep -oP 'pid=\K[0-9]+' | sort -u)
if [ -n "$PIDS" ]; then
    for p in $PIDS; do
        echo "Killing PID $p on :8001"
        kill "$p" 2>/dev/null || echo "kill failed for $p"
    done
    sleep 2
fi
# 兜底：按进程名精确匹配（排除当前 shell 与 grep）
for p in $(pgrep -f 'uvicorn src.gateway.app'); do
    if [ "$p" != "$$" ]; then
        echo "Fallback killing PID $p"
        kill "$p" 2>/dev/null
    fi
done
sleep 1
ss -tln 2>/dev/null | grep ':8001' && echo "PORT-STILL-OCCUPIED" || echo "PORT-8001-FREE"
