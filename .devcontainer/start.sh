#!/usr/bin/env bash
# Starts the gateway, the operations console and the IT Help Desk inside a
# GitHub Codespace. Runs on every Codespace start; logs go to /tmp/*.log.
#
#   Gateway API         port 8000
#   Operations console  port 8501   (opens in the browser)
#   IT Help Desk        port 8502
#
# The Codespace is private to whoever opened it, so the gateway runs without
# API keys or passwords here. If a GROQ_API_KEY Codespaces secret exists, the
# live Groq provider is enabled as well.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data

for port in 8000 8501 8502; do
  pkill -f "port[ =]$port" 2>/dev/null || true
done

export ENVIRONMENT=development
export DEFAULT_PROVIDER=fake
export RELIABILITY_FALLBACK_PROVIDER=fake
export RELIABILITY_TIMEOUT_SECONDS=10
export FAKE_PROVIDER_STRUCTURED_OUTPUT=true
export FAULT_SIMULATOR_ENABLED=true
export MODEL_VERSION_MANIFEST=config/model_versions.groq.json
export DATABASE_ENABLED=true
export DATABASE_URL="sqlite+aiosqlite:///./data/codespace.db"
export DATABASE_AUTO_CREATE=true
export SECURITY_REQUIRE_AUTH=false
if [ -n "${GROQ_API_KEY:-}" ]; then
  export OPENAI_API_KEY="$GROQ_API_KEY"
  export OPENAI_BASE_URL=https://api.groq.com/openai/v1
  export OPENAI_MODELS=llama-3.3-70b-versatile,llama-3.1-8b-instant
  export OPENAI_DEFAULT_MODEL=llama-3.3-70b-versatile
  echo "Groq key found: live AI provider enabled."
else
  echo "No GROQ_API_KEY secret: running with the offline Simulated AI only."
fi

nohup python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log \
  > /tmp/gateway.log 2>&1 &

for _ in $(seq 1 60); do
  if curl -fs http://127.0.0.1:8000/health/ready > /dev/null; then break; fi
  sleep 1
done
curl -fs http://127.0.0.1:8000/health/ready > /dev/null \
  || { echo "The gateway did not start; see /tmp/gateway.log"; tail -n 30 /tmp/gateway.log; exit 1; }

# The console and the Help Desk call the gateway from inside the Codespace.
unset OPENAI_API_KEY GROQ_API_KEY
export DASHBOARD_API_BASE_URL=http://127.0.0.1:8000
export DASHBOARD_REQUEST_TIMEOUT_SECONDS=60
export DASHBOARD_DATA_DIR=./data/console
export SERVICEDESK_GATEWAY_URL=http://127.0.0.1:8000
export SERVICEDESK_DB=./data/servicedesk.db

# Codespaces serves the apps through its own HTTPS proxy, so Streamlit's
# same-origin checks are relaxed here (and only here).
STREAMLIT_FLAGS=(--server.address 0.0.0.0 --server.headless true
  --server.enableCORS false --server.enableXsrfProtection false
  --browser.gatherUsageStats false)

nohup python -m streamlit run dashboard/app.py --server.port 8501 "${STREAMLIT_FLAGS[@]}" \
  > /tmp/console.log 2>&1 &
nohup python -m streamlit run servicedesk/app.py --server.port 8502 "${STREAMLIT_FLAGS[@]}" \
  --theme.base light --theme.primaryColor "#EA580C" \
  > /tmp/helpdesk.log 2>&1 &

echo "Gateway ready. Console on port 8501, IT Help Desk on port 8502 (see the PORTS tab)."
