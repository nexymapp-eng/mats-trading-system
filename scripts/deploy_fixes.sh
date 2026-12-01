#!/bin/bash
# =============================================================
# MATS Rebuild & Deploy Script
# Run this manually: bash scripts/deploy_fixes.sh
# =============================================================
set -e

cd "$(dirname "$0")/.."
echo "Working directory: $(pwd)"
echo ""

echo "=== Step 1: Stopping all containers ==="
docker compose down
echo "Done."
echo ""

echo "=== Step 2: Rebuilding ALL images (no cache) ==="
docker compose build --no-cache
echo "Done."
echo ""

echo "=== Step 3: Starting all services ==="
docker compose up -d
echo "Done."
echo ""

echo "=== Step 4: Waiting 40s for health checks ==="
sleep 40

echo ""
echo "=== Step 5: Container Status ==="
docker ps --format "table {{.Names}}\t{{.Status}}"

echo ""
echo "=== Step 6: Health Checks ==="
# Ports come from .env (single source of configuration) with the same
# defaults as shared/config.py — no hardcoded ports here.
if [ -f .env ]; then
  ORCHESTRATOR_PORT=$(grep -E '^ORCHESTRATOR_PORT=' .env | cut -d= -f2)
  SHARIAH_PORT=$(grep -E '^SHARIAH_PORT=' .env | cut -d= -f2)
  TECHNICAL_PORT=$(grep -E '^TECHNICAL_PORT=' .env | cut -d= -f2)
  NEWS_PORT=$(grep -E '^NEWS_PORT=' .env | cut -d= -f2)
  MONITORING_PORT=$(grep -E '^MONITORING_PORT=' .env | cut -d= -f2)
  RISK_PORT=$(grep -E '^RISK_PORT=' .env | cut -d= -f2)
  BROKER_PORT=$(grep -E '^BROKER_PORT=' .env | cut -d= -f2)
fi
ORCH_PORT="${ORCHESTRATOR_PORT:-8000}"
SHARIAH_PORT="${SHARIAH_PORT:-8001}"
TECH_PORT="${TECHNICAL_PORT:-8002}"
NEWS_PORT="${NEWS_PORT:-8003}"
MON_PORT="${MONITORING_PORT:-8004}"
RISK_PORT="${RISK_PORT:-8005}"
BROKER_PORT="${BROKER_PORT:-8006}"

for entry in "Orchestrator:${ORCH_PORT}" "Shariah:${SHARIAH_PORT}" "Technical:${TECH_PORT}" "News:${NEWS_PORT}" "Monitoring:${MON_PORT}" "Risk Agent:${RISK_PORT}" "Broker:${BROKER_PORT}"; do
  name="${entry%%:*}"
  port="${entry##*:}"
  echo -n "${name} (${port}): "
  curl -sf "http://localhost:${port}/health" | python -m json.tool 2>/dev/null && echo "" || echo "FAILED"
done

echo ""
echo "=== Step 7: Trigger a manual scan to test ==="
API_KEY=$(grep MATS_API_KEY .env | cut -d= -f2)
echo "Triggering scan..."
curl -sf -X POST http://localhost:8000/scan \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" | python -m json.tool 2>/dev/null || echo "SCAN FAILED"

echo ""
echo "=== COMPLETE ==="
echo "Check orchestrator logs with: docker logs mats-orchestrator --tail 50"
