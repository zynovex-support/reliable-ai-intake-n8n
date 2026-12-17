#!/bin/sh
# Container entrypoint: import credentials and workflows from the repo, publish them, start n8n,
# then create the data tables through the setup webhook. Safe to run on every start.
set -eu

DATA=/home/node/.n8n
SRC=/raiin
PORT="${N8N_PORT:-5678}"
READY=/tmp/raiin-ready
log() { echo "[raiin] $*"; }
rm -f "$READY"

wait_healthy() {
  i=0
  until wget -qO- "http://127.0.0.1:${PORT}/healthz/readiness" >/dev/null 2>&1; do
    i=$((i + 1))
    if [ "$i" -gt 180 ]; then log "n8n did not become healthy"; return 1; fi
    sleep 1
  done
}

# Run an n8n CLI command quietly; print its output only if it fails.
cli() {
  if ! n8n "$@" >"$DATA/raiin-cli.log" 2>&1; then
    grep -v "license SDK" "$DATA/raiin-cli.log" || true
    log "n8n $1 failed"
    return 1
  fi
}

# Secrets are only needed to render credentials; the n8n server process does not get them,
# so workflow expressions ($env) cannot read API keys.
SECRET_VARS="INTAKE_API_KEY LLM_PRIMARY_API_KEY LLM_FALLBACK_API_KEY SHEETS_ACCESS_TOKEN HUBSPOT_ACCESS_TOKEN
GOOGLE_SA_PRIVATE_KEY MCP_BEARER_TOKEN TELEGRAM_BOT_TOKEN GUARDRAILS_LLM_API_KEY APPROVAL_API_KEY"
start_n8n() {
  set --
  for v in $SECRET_VARS; do set -- "$@" -u "$v"; done
  exec env "$@" n8n start
}

# n8n 3.x creates its encryption keys on the first `n8n start`; CLI imports need them.
if [ ! -f "$DATA/.raiin-initialised" ]; then
  log "first start: initialising database and encryption keys"
  start_n8n >"$DATA/raiin-first-start.log" 2>&1 &
  pid=$!
  wait_healthy
  kill -TERM "$pid"
  wait "$pid" || true
  touch "$DATA/.raiin-initialised"
fi

log "importing credentials"
(umask 077 && node "$SRC/bootstrap/render-credentials.mjs" >"$DATA/raiin-credentials.json")
cli import:credentials --input="$DATA/raiin-credentials.json" || { rm -f "$DATA/raiin-credentials.json"; exit 1; }
rm -f "$DATA/raiin-credentials.json"

log "importing and publishing workflows"
node "$SRC/bootstrap/prepare-workflows.mjs" "$SRC/workflows" "$DATA/raiin-workflows"
cli import:workflow --separate --input="$DATA/raiin-workflows"
# Sub-workflows first: n8n refuses to publish a workflow whose sub-workflows are unpublished.
for name in alert errors sheets hubspot telemetry approval process replay_core replay sweep_core sweeper intake \
  mcp_tools mcp ops; do
  id=$(node -p 'JSON.parse(require("fs").readFileSync(process.argv[1])).id' "$SRC/workflows/$name.json")
  cli publish:workflow --id="$id"
done

log "starting n8n"
start_n8n &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null' TERM INT
wait_healthy
node "$SRC/bootstrap/setup-tables.mjs"
echo ready >"$READY"
log "ready"
# A signal interrupts `wait`; keep waiting so n8n can finish in-flight executions before we exit.
set +e
wait "$pid"
rc=$?
while kill -0 "$pid" 2>/dev/null; do
  wait "$pid"
  rc=$?
done
exit "$rc"
