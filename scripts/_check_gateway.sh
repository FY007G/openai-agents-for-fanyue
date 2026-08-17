#!/bin/bash
sleep 3
echo "=== PORT CHECK ==="
ss -tln 2>/dev/null | grep ':8001' && echo "PORT-8001-LISTENING" || echo "PORT-8001-NOT-LISTENING"
echo "=== HEALTH ==="
curl -s -o /dev/null -w "health HTTP %{http_code}\n" http://localhost:8001/health
echo "=== DOCS (whatsapp route) ==="
curl -s http://localhost:8001/docs | grep -o '/webhook/whatsapp' | head -1
echo "=== LOG TAIL ==="
tail -15 /mnt/d/Desktop/openai_agents_for_fanyue_clean/logs_gateway.txt
