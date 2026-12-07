#!/usr/bin/env bash
# Start the API (127.0.0.1:8787) and the web UI (127.0.0.1:5173) for local development.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data
if [ ! -f .env ]; then
  {
    echo "GATEHOUSE_API_TOKEN=$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(24))')"
    echo "GATEHOUSE_AGENT_TOKEN=$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(24))')"
    echo "GATEHOUSE_LIVE_DNS=0"
  } > .env
  chmod 600 .env
fi
set -a; . ./.env; set +a
export PYTHONPATH=apps/api:packages/shared:packages/proxy-engine:packages/dns-providers:packages/service-discovery:packages/ingress:packages/certificate-manager:agents
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8787 &
API=$!
trap 'kill $API 2>/dev/null || true' EXIT
cd apps/web && npm run dev -- --host 127.0.0.1
