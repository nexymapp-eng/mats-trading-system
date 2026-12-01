#!/bin/bash
# Rebuild and restart MATS containers with updated code
# Ports come from .env (single source of configuration) with the same
# defaults as shared/config.py — no hardcoded ports here.
cd "$(dirname "$0")/.."

# Load port overrides from .env when present
if [ -f .env ]; then
  # shellcheck disable=SC1091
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

echo "=== Stopping containers ==="
docker compose down

echo ""
echo "=== Building fresh images ==="
docker compose build --no-cache orchestrator

echo ""
echo "=== Starting all services ==="
docker compose up -d

echo ""
echo "=== Waiting for health checks (30s) ==="
sleep 30

echo ""
echo "=== Container status ==="
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"

for entry in "Orchestrator:${ORCH_PORT}" "Shariah:${SHARIAH_PORT}" "Technical:${TECH_PORT}" "News:${NEWS_PORT}" "Monitoring:${MON_PORT}" "Risk Agent:${RISK_PORT}" "Broker:${BROKER_PORT}"; do
  name="${entry%%:*}"
  port="${entry##*:}"
  echo ""
  echo "=== ${name} health (${port}) ==="
  curl -sf "http://localhost:${port}/health" | python -m json.tool 2>/dev/null || echo "UNHEALTHY"
done

echo ""
echo "=== Done ==="
