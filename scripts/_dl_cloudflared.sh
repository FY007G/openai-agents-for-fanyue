#!/bin/bash
# Temp download of cloudflared into ~/.local/bin
set -e
mkdir -p ~/.local/bin
DEST=~/.local/bin/cloudflared
URL=https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64

if curl -sL -m 120 -o "$DEST" "$URL" && [ -s "$DEST" ]; then
  echo "downloaded from github"
else
  echo "github failed, trying mirror ghfast.top"
  curl -sL -m 120 -o "$DEST" "https://ghfast.top/$URL"
fi

chmod +x "$DEST"
"$DEST" --version
