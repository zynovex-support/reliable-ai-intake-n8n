#!/usr/bin/env bash
# One-command acceptance run: clean stack -> sheets phase -> hubspot phase -> reports/acceptance.md
# Set RAIIN_KEEP_STATE=1 to reuse an existing stack instead of starting from `down -v`.
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE=(docker compose -p raiin --profile test)
PY=${PYTHON:-python3}

echo "==> workflow JSON is up to date"
"$PY" tools/build_workflows.py --check

if [ ! -x .venv/bin/pytest ]; then
  echo "==> creating .venv with pytest"
  "$PY" -m venv .venv
  .venv/bin/pip install -q -r tests/requirements.txt
fi

rm -rf reports/raw && mkdir -p reports/raw
if [ "${RAIIN_KEEP_STATE:-0}" != "1" ]; then
  echo "==> starting from a clean stack (docker compose down -v)"
  "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
fi

collect_logs() { "${COMPOSE[@]}" logs --no-color >"reports/raw/compose-$1.log" 2>&1 || true; }

rc=0
echo "==> phase 1: CRM_TARGET=sheets (all tests)"
export APPROVAL_CHANNEL=webhook
CRM_TARGET=sheets "${COMPOSE[@]}" up -d --wait --wait-timeout 300
CRM_TARGET=sheets RAIIN_PHASE=sheets .venv/bin/pytest -q || rc=1
collect_logs sheets

echo "==> phase 2: CRM_TARGET=hubspot (CRM tests)"
CRM_TARGET=hubspot "${COMPOSE[@]}" up -d --wait --wait-timeout 300 n8n-test
CRM_TARGET=hubspot RAIIN_PHASE=hubspot .venv/bin/pytest -q -m crm || rc=1
collect_logs hubspot

echo "==> phase 3: APPROVAL_CHANNEL=telegram (mock Telegram Bot API)"
export APPROVAL_CHANNEL=telegram
CRM_TARGET=sheets "${COMPOSE[@]}" up -d --wait --wait-timeout 300 n8n-test
CRM_TARGET=sheets RAIIN_PHASE=telegram .venv/bin/pytest -q -m telegram || rc=1
collect_logs telegram

echo "==> report"
"$PY" scripts/make_report.py || rc=1
exit $rc
