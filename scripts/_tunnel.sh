#!/bin/bash
# scripts/_tunnel.sh — Cloudflare quick tunnel for the Gateway (port 8001)
#
# No account/token needed. The public URL is a random *.trycloudflare.com
# domain that stays valid while the process runs (it changes on restart).
#
# Usage (run inside WSL):
#   bash scripts/_tunnel.sh start    # start tunnel, print public URL
#   bash scripts/_tunnel.sh url      # print current public URL
#   bash scripts/_tunnel.sh status   # tunnel process + URL
#   bash scripts/_tunnel.sh stop     # stop the tunnel
set -u

CLOUDFLARED="${CLOUDFLARED:-$HOME/.local/bin/cloudflared}"
PORT="${TUNNEL_PORT:-8001}"
LOG="$HOME/.cloudflared-gw.log"
URL_REGEX='https://[a-z0-9-]+\.trycloudflare\.com'

find_url() {
  [ -f "$LOG" ] && grep -oE "$URL_REGEX" "$LOG" | tail -n 1
}

start() {
  if [ ! -x "$CLOUDFLARED" ]; then
    echo "cloudflared not found at $CLOUDFLARED — run scripts/_dl_cloudflared.sh first" >&2
    exit 1
  fi
  if ! ss -tln | grep -qE ":$PORT([[:space:]]|$)"; then
    echo "Gateway is not listening on port $PORT — start the gateway first" >&2
    exit 1
  fi
  url=$(find_url)
  if [ -n "$url" ] && pgrep -f "cloudflared tunnel" >/dev/null 2>&1; then
    echo "Tunnel already running: $url"
    return 0
  fi
  # stale URL in log while the process is dead — start fresh
  rm -f "$LOG"
  # setsid detaches from the current process group so the tunnel survives
  # the parent shell exiting (WSL reaps nohup'd children otherwise).
  setsid "$CLOUDFLARED" tunnel --url "http://localhost:$PORT" --no-autoupdate \
    >"$LOG" 2>&1 < /dev/null &
  echo "Starting cloudflared tunnel (log: $LOG)..."

  url=""
  for _ in $(seq 1 30); do
    sleep 1
    url=$(find_url)
    [ -n "$url" ] && break
  done

  if [ -n "$url" ]; then
    echo "Tunnel URL: $url"
    echo "Webhook URL: $url/webhook/messenger"
  else
    echo "Tunnel may still be starting — tail -f $LOG" >&2
  fi
}

url() { find_url; }

status() {
  url=$(find_url)
  if pgrep -f "cloudflared tunnel" >/dev/null 2>&1; then
    echo "RUNNING${url:+  $url}"
  else
    echo "NOT RUNNING"
  fi
}

stop() {
  if pkill -f "cloudflared tunnel" 2>/dev/null; then
    echo "Tunnel stopped"
  else
    echo "No tunnel running"
  fi
}

case "${1:-}" in
  start) start ;;
  url) url ;;
  status) status ;;
  stop) stop ;;
  *) echo "Usage: $0 {start|url|status|stop}"; exit 1 ;;
esac
