# Reliable AI intake for n8n

[![test](https://github.com/zynovex-support/reliable-ai-intake-n8n/actions/workflows/test.yml/badge.svg)](https://github.com/zynovex-support/reliable-ai-intake-n8n/actions/workflows/test.yml)

An n8n workflow set that sends website form leads to an LLM for classification and writes them to
Google Sheets or HubSpot **without silently dropping or corrupting a lead**: not when the model
fails, returns nothing or garbage, or rate-limits you; not when the CRM is down; not when n8n is
killed mid-run. Big or uncertain leads wait for a human. Every failure mode is an automated test.

> Independent demo project, not client work. All data is synthetic.

https://github.com/user-attachments/assets/ef22821b-dd32-4240-8d55-f2c047c6ecfa

*98-second screen recording of the real stack (deterministic mock LLM and CRM for fault injection): a normal lead, a duplicate, a blocked prompt injection, an LLM outage with fallback, a human approval, a CRM outage replayed from the dead-letter queue, and the lead's trace in Jaeger.*

| Proof | Result |
|---|---|
| [Acceptance report](reports/acceptance.md) | **59 of 59** fault-injection checks pass from a clean stack (Sheets, HubSpot, Telegram approvals) |
| [Evaluation on real models](reports/evaluation.md) | 46 labelled synthetic leads: intent accuracy **100 %** (larger model) / **96 %** (small model, ~1/7 of the cost); 4/4 injection attempts blocked; CI gate on accuracy |
| [Trace screenshot](docs/trace-lead-fallback.png) | one trace per lead with model, calls, fallback flag, latency, tokens and cost |
| [Real integrations](reports/real-integrations.md) | real model + **real Google Sheets** (6/6: write, duplicate, same email, formula injection, header changed -> DLQ -> replay) and **real HubSpot** (4/4); a **real Telegram approval** pressed on a phone wrote the lead exactly once; results read back from each API |
| [Real-model smoke test](reports/real-smoke.md) | 3 leads through a real OpenAI-compatible gateway into the real Google Sheet, schema-valid |
| [Case study](docs/case-study.md) · [research notes](docs/research-notes.md) · [demo script](docs/demo-script.md) | failure modes, design, n8n 3.6.6 findings, 90-second walkthrough |

## The problem

A typical request on freelance boards: *"Our n8n workflow sends contact-form submissions to Claude
for extraction, then writes the result to Google Sheets. Sometimes the AI node fails or returns an
empty result and the whole workflow breaks."* The usual fixes (turn on "Retry on fail", add a
fallback model) help, but they do not answer: what happens to the lead when all retries fail? What
if the model returns valid-looking JSON with the wrong fields? What if the same form is submitted
twice, or the CRM times out after it already saved the row?

## What this does

- **Guarded intake.** Header-authenticated webhook; field validation with all errors returned at
  once (400); n8n's **Guardrails** node blocks common prompt-injection phrasing (422) and masks
  emails, phone numbers (also with country codes), card numbers and similar PII before any text
  reaches the model. An optional LLM jailbreak check (Guardrails LLM mode, off by default) adds a
  second opinion for one extra model call.
- **Strict structured extraction.** The model must return `intent`, `budget_band`, `urgency`,
  `summary` and `confidence` from fixed enums, enforced by the provider (`json_schema`, strict) and
  re-validated in the workflow. Name, email and company come from the form, never from the model.
- **Bounded retries and fallback.** Empty, non-JSON or schema-invalid output and 5xx/timeouts are
  retried with exponential backoff; **429 waits for `Retry-After`** (capped). After 3 primary
  attempts the fallback model gets 2 more, inside a 60 s deadline.
- **Circuit breaker.** After 3 consecutive leads fail at the model, new leads skip the model and go
  straight to the dead-letter queue for 5 minutes, instead of hammering a broken API.
- **Idempotency.** `Idempotency-Key` header, or a hash of the normalised payload. A duplicate gets
  the original response (`Idempotent-Replayed: true`) and causes no second model call or CRM write,
  also under concurrent requests.
- **Human in the loop.** Leads below a confidence threshold or in a high budget band are not written
  directly: a reviewer gets **Approve / Decline buttons in Telegram** (n8n Send-and-Wait) or a webhook
  with a resume URL. Approve writes exactly once (double clicks included), decline records the reason,
  silence times out to the DLQ. Who decided and when is stored.
- **Nothing lost.** Any failure after acceptance lands in a dead-letter queue (n8n Data Table) with
  stage, reason and attempt count, raises an alert (record + optional webhook) and the caller gets
  `202 queued`. A **lease sweeper** queues leads left in `processing` by a killed n8n. Replays claim
  each entry first, so overlapping replays cannot double-process it.
- **Switchable CRM.** `CRM_TARGET=sheets` (header check, dedupe by email, append) or
  `CRM_TARGET=hubspot` (search by email, update or create, 409 and 429 handled). Both neutralise
  spreadsheet formulas.
- **Measured.** A golden set of 50 synthetic leads, per-field accuracy, confusion matrix, latency,
  tokens and cost per lead for two models, and a regression gate (`make eval`, CI on the mock).
- **Observable.** Optional OpenTelemetry tracing to a collector and Jaeger (`make obs`): n8n's
  workflow spans plus one summary span per lead, joined to the caller's trace.
- **Agent-ready.** An **MCP server** (`/mcp/lead-tools`, Bearer auth) exposes `search_leads`,
  `get_lead_status`, `list_dead_letters` and `replay_dead_letter`; the write tool only files an
  approval request, and nothing runs until a person approves it.

## Architecture

```mermaid
flowchart LR
    form([Website form]) -->|POST /webhook/leads<br/>X-API-Key| V[Validate input]
    V -->|invalid| R400[400 + reason]
    V --> G{Guardrails:<br/>injection rules<br/>+ optional LLM check}
    G -->|match| R422[422 + logged]
    G --> M[Guardrails:<br/>mask PII]
    M --> I{Idempotency<br/>claim}
    I -->|duplicate| Rdup[original response]
    I --> P

    subgraph P [Process lead]
        direction LR
        CB{Circuit<br/>open?} -->|no| L[LLM call<br/>primary / fallback]
        L --> C{valid JSON<br/>+ schema?}
        C -->|retry: backoff or<br/>Retry-After| L
        C -->|ok| HQ{Needs<br/>approval?}
        HQ -->|no| CRM{CRM_TARGET}
        CRM --> S[Sheets adapter]
        CRM --> H[HubSpot adapter]
    end

    HQ -->|yes| AP[Lead approval<br/>Telegram / webhook]
    AP -->|approve| CRM
    AP -->|reject| RJ[rejected + reason]
    AP -->|timeout| DLQ
    CB -->|open| DLQ[(DLQ<br/>Data Table)]
    C -->|attempts exhausted| DLQ
    S & H -->|write failed| DLQ
    SW[Lease sweeper<br/>every minute] -->|stuck leads| DLQ
    DLQ --> A[Alert record<br/>+ webhook]
    DLQ -.->|replay| P
    MCP([AI agent via MCP]) -.->|read tools| DLQ
    MCP -.->|replay_dead_letter| AP
    P -.->|lead span| OT[(OpenTelemetry<br/>collector + Jaeger)]
```

Workflows (in `n8n/workflows/`, imported and published automatically on container start):

| Workflow | Role |
|---|---|
| `Lead intake (webhook)` | validation, guardrails, idempotency claim, HTTP responses |
| `Process lead (LLM + CRM)` | circuit breaker, LLM retry loop, schema check, approval gate, CRM switch, DLQ |
| `Lead approval (HITL)` | Telegram Send-and-Wait or webhook + Wait; approve / reject / timeout |
| `CRM adapter: Google Sheets` / `CRM adapter: HubSpot` | one sub-workflow per target |
| `DLQ replay (webhook)` / `Replay DLQ entries` | claim and reprocess open DLQ entries |
| `Lease sweeper (schedule + webhook)` / `Sweep stale leads` | queue leads stuck in `processing` |
| `MCP server: lead tools` / `MCP tool implementations` | MCP Server Trigger and its four tools |
| `Emit lead span (OpenTelemetry)` | one OTLP span per lead, when tracing is on |
| `Raise alert`, `Error handler` | alert record + optional webhook; n8n Error Workflow |
| `Ops: setup, state, reset` | create data tables, inspect them, reset (test stack only) |

State lives in five n8n Data Tables: `raiin_leads` (one row per accepted lead, also the idempotency
record), `raiin_dlq`, `raiin_circuit`, `raiin_events` (rejections, alerts, decisions) and
`raiin_approvals` (request, decision, reviewer, `responded_at`).

## Acceptance tests

`make test` starts the stack from scratch (`docker compose down -v`) and runs three phases: everything
with `CRM_TARGET=sheets`; the CRM tests again with `CRM_TARGET=hubspot`; the Telegram approval tests
with `APPROVAL_CHANNEL=telegram` against a mock Bot API. It writes
[`reports/acceptance.md`](reports/acceptance.md) (scenario, expected, actual, result, time). The mocks
([`mocks/server.py`](mocks/server.py), Python stdlib) record every request, so the tests assert on what
the model actually received and what the CRM actually stored.

| Scenario | Asserted outcome |
|---|---|
| Normal submit | 200, exactly one CRM record, one LLM call |
| Missing / invalid fields | 400 listing each problem, no LLM call, rejection logged |
| Duplicate submit; same `Idempotency-Key`; 5 concurrent identical requests | original response, one record, one LLM call; reused key with a different payload is 422 |
| Prompt injection; optional LLM jailbreak check (flags / model down) | 422 with no extraction call / 422 / fails open and logs |
| PII in the message, including `+44 20 ...` numbers | model request contains placeholders, not the values |
| LLM empty once / always; non-JSON; schema-invalid | retry then success / 202 + DLQ after exactly 5 calls; never written |
| 429 with `Retry-After: 2`; never recovers; `Retry-After: 120` | waits >= 2 s; bounded at 5 calls; switches to the fallback at once |
| Primary model down (500) / timeout | 3 primary attempts then the fallback / abandoned and retried |
| Circuit breaker | after 3 failed leads, the next 2 go to the DLQ with **0** model calls; resets after a success |
| CRM write fails | 202, DLQ entry, alert record + webhook, error-workflow alert |
| DLQ replay; two replays at once; targeted replay | exactly one record; entry claimed once; the named lead regardless of queue position |
| High-value lead approved; low-confidence lead rejected; nobody answers; double click; mistyped decision; no key or the intake key | written once after approval / rejected with reason / DLQ `approval_timeout` + alert / one write / DLQ, not a rejection / 403 |
| Telegram: Approve / Decline buttons; Bot API down | one record / rejected / DLQ with the delivery error, never stuck |
| n8n SIGKILLed mid-processing | lead stuck, swept to the DLQ after the lease, replayed once |
| MCP client (official Python SDK) | 4 tools listed, bad token refused, search/status work, `replay_dead_letter` waits for approval |
| Lead span with caller `traceparent` | span joins the caller's trace with model slot, calls, fallback flag, latency |
| Sheets: lost response after a write; header changed; email already listed | no re-append; refuses to write; no duplicate row |
| HubSpot: existing contact / 409 race / 429 | update / update of the existing ID / waits for `Retry-After` |
| Formula injection | `=HYPERLINK(...)`, `@SUM(...)`, `-2+3+cmd\|...` get a leading `'`; `+1 555 010 0199` stays readable |

CI runs the same script on `ubuntu-latest`, then the evaluation gate against the mock model, and
uploads both reports.

## Evaluation

[`eval/golden-leads.jsonl`](eval/golden-leads.jsonl) holds 50 synthetic leads: 15 new projects, 9
support requests, 6 partnership offers, 6 job applications, 6 spam messages, 4 other, and 4
prompt-injection attempts; tricky cases include monthly budgets, budget ranges, euros, all-caps
outages, gibberish and three messages in Spanish, French and German. `make eval` sends every lead
through the production webhook once per model (each model as the only model, fallback off; it clears
the real profile's data tables first and restores the normal settings afterwards, so never point it at
production data) and writes
[`reports/evaluation.md`](reports/evaluation.md):

| Metric | larger model (`strong`) | small model (`cheap`) |
|---|---|---|
| Intent accuracy | 100 % (46/46) | 96 % (44/46) |
| Budget band / urgency accuracy | 96 % / 93 % | 96 % / 83 % |
| Injection attempts blocked | 4/4 | 4/4 |
| Latency p50 / p95 (end to end) | 2.3 s / 2.9 s | 4.8 s / 6.2 s |
| Cost per lead | $0.0026 | $0.00037 |

The gate fails `make eval` if the primary model's intent accuracy drops below 85 % (90 % would also
pass today; 85 % leaves room for label noise). CI runs the same pipeline against the deterministic
mock model, a keyword baseline that scores 61 % and must not drop below 60 % (any change means the
text reaching the model or the results changed). n8n's built-in Evaluations feature needs the editor
or a user API key; see [research note 13](docs/research-notes.md).

## Quick start

Requirements: Docker with Compose v2, Python 3.10+ (for the test runner), `make`.

```bash
cp .env.example .env        # only needed for the real profile; the test profile has its own values
make test                   # clean stack, three phases, writes reports/acceptance.md (about 8 minutes)
make up && make eval-mock   # evaluation pipeline against the deterministic mock model
make obs && make demo       # tracing stack + the scripted walkthrough (docs/demo-script.md)
```

To click around: `make up`, then open http://localhost:5678 (create the owner account on first
visit) and try a lead:

```bash
curl -s http://localhost:5678/webhook/leads -H 'X-API-Key: test-intake-key' \
  -H 'Content-Type: application/json' \
  -d '{"name":"Dana Reyes","email":"dana@example.com","company":"Northwind Clinics",
       "message":"We want our web form leads routed into HubSpot. Budget about 30k."}'
```

Script a failure on the mock model, for example two 429s:

```bash
curl -s http://localhost:19001/_control \
  -d '{"queue":[{"type":"status","status":429,"retry_after":2},{"type":"status","status":429,"retry_after":2}]}'
```

`make down` stops everything; `make clean` also deletes the volumes (n8n state is rebuilt from the
repo on every start).

### HTTP API

| Endpoint | Purpose |
|---|---|
| `POST /webhook/leads` | submit a lead: `name`, `email`, `message` required; `company`, `phone`, `source` optional; optional `Idempotency-Key` header |
| `POST /webhook/dlq/replay` | replay open DLQ entries; optional body `{"lead_key": "...", "limit": 20}` |
| `GET /webhook/ops/state?table=leads\|dlq\|events\|circuit\|approvals` | list a data table |
| `POST /webhook/ops/sweep` | run the lease sweeper now (it also runs every minute) |
| `POST /webhook/ops/reset` | clear all tables; only when `RAIIN_ALLOW_RESET=true` (test stack) |
| `POST <approve_url>` | answer an approval request (webhook channel) with the reviewer key: `{"decision": "approve"\|"reject", "reason", "reviewer"}` |
| `POST /mcp/lead-tools` | MCP server (streamable HTTP), `Authorization: Bearer <MCP_BEARER_TOKEN>` |

The webhooks require the `X-API-Key` header. Responses: `200 accepted` (with extraction, CRM record
and model usage), `202 pending_approval` (waiting for a person), `202 queued` (in the DLQ, will be
replayed), `200 rejected` (a reviewer declined it), `400` validation, `409` duplicate still in
progress (`Retry-After: 5`), `422` prompt injection or reused idempotency key, `403` bad API key.
Send a W3C `traceparent` header to put the lead into your own trace.

## Configuration

### Model provider

The model is called through the OpenAI-compatible `/chat/completions` API, so any compatible
endpoint works: OpenAI, Azure OpenAI, Claude through Anthropic's OpenAI-compatible endpoint or a
gateway such as LiteLLM or OpenRouter, or a self-hosted model. Primary and fallback are configured
separately and can be different providers:

```dotenv
LLM_PRIMARY_BASE_URL=https://api.anthropic.com/v1
LLM_PRIMARY_MODEL=<a Claude model ID>
LLM_PRIMARY_API_KEY=...
LLM_FALLBACK_BASE_URL=https://api.openai.com/v1
LLM_FALLBACK_MODEL=<a smaller, cheaper model>
LLM_FALLBACK_API_KEY=...
LLM_RESPONSE_FORMAT=json_schema
```

`json_schema` asks the provider for strict structured output. If an endpoint does not support
`response_format`, use `json_object` or `none`: the schema is also in the system prompt and the
reply is validated in the workflow either way, so a non-conforming answer is retried, never written.

Retry policy, deadline, breaker thresholds and the optional output cap (`LLM_MAX_TOKENS`; leave it unset
for reasoning models) are environment variables too (see
[`.env.example`](.env.example)). Then `make real-up`, and `make real-smoke` to send three synthetic
leads and write `reports/real-smoke.md`. If the endpoint hostname only resolves on the host (VPN or
private DNS), set `LLM_EXTRA_HOST=name:ip`.

### CRM target

`CRM_TARGET=sheets` or `CRM_TARGET=hubspot`, then restart (`make real-up`). Both adapters pass the
fault-injection suite against the mocks and the key scenarios against live accounts
([real integrations report](reports/real-integrations.md)): `make real-sheets-check
GOOGLE_SA_KEY_FILE=...` and `make real-hubspot-smoke HUBSPOT_ENV_FILE=...` (a file with
`HUBSPOT_TOKEN=`). Both scripts reset their demo data first, so point them at demo accounts only.

**Google Sheets.** Create a Google Cloud project, enable the Sheets API, create a service account
and a JSON key, and share the spreadsheet with the service account's email as Editor. Then:

```dotenv
CRM_TARGET=sheets
SHEETS_AUTH=google_service_account
SHEETS_SPREADSHEET_ID=<the ID from the sheet URL>
SHEETS_TAB=Leads
GOOGLE_SA_EMAIL=<name>@<project>.iam.gserviceaccount.com
GOOGLE_SA_PRIVATE_KEY=-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n
```

On start, the adapter's HTTP nodes are switched to n8n's *Google Service Account API* credential,
which requests and refreshes access tokens itself. The tab may be empty (the header row is written)
or must start with exactly: `Lead Key | Received At | Name | Email | Company | Phone | Intent |
Budget Band | Urgency | Summary | Confidence | Needs Review`.

**HubSpot.** Create a private app with `crm.objects.contacts.read` and `crm.objects.contacts.write`
and either add these custom contact properties (single-line text is enough): `raiin_lead_id`,
`raiin_intent`, `raiin_budget_band`, `raiin_urgency`, `raiin_summary`, `raiin_confidence`,
`raiin_needs_review` (`HUBSPOT_PROPERTY_MODE=custom`, the default; `make real-hubspot-smoke` creates
them when the token has `crm.schemas.contacts.write`), or set `HUBSPOT_PROPERTY_MODE=standard` to put
the extraction into the default `message` property, tagged `[raiin] lead <key>`. HubSpot rejects
unknown properties, and so does the mock. The live run used `standard` mode (the demo token had no
schema-write scope).

```dotenv
CRM_TARGET=hubspot
HUBSPOT_ACCESS_TOKEN=pat-...
```

### Human approval

Set `APPROVAL_CHANNEL=telegram`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (or `webhook` and
`APPROVAL_WEBHOOK_URL`). Leads with `confidence < APPROVAL_CONFIDENCE_BELOW` (0.6) or a budget band in
`APPROVAL_BUDGET_BANDS` (`over_50k`) wait for a decision for `APPROVAL_TIMEOUT_SECONDS`. The buttons
and resume URLs point at `WEBHOOK_URL`, so it must be reachable from the reviewer's phone. Webhook-channel
decisions must carry `X-API-Key: <APPROVAL_API_KEY>`, a key separate from the intake key so a form
backend cannot approve its own leads; Telegram links are signed by n8n. Anything other than
`approve`/`reject`, an undeliverable request or an unknown channel sends the lead to the DLQ (a replay
asks again) rather than leaving it waiting. `APPROVAL_MODE=off` disables the gate.

### MCP server

Point any MCP client that supports streamable HTTP at `http://<host>:5678/mcp/lead-tools` with
`Authorization: Bearer <MCP_BEARER_TOKEN>`. Read tools mask emails (`d***@example.com`).
`replay_dead_letter` returns `pending_approval` and sends an approval request through the same channel
as lead approvals; the replay runs only after a person approves it.

### Tracing

`make obs` starts the test stack with an OpenTelemetry collector and Jaeger at
http://localhost:16686. For the real profile, add the `obs` profile and set `N8N_OTEL_ENABLED=true`
and `OTEL_LEAD_SPAN_ENDPOINT=http://otel-collector:4318/v1/traces` in `.env`. Services: `n8n`
(workflow and node spans) and `raiin-lead-intake` (one span per lead). If the caller sends a `traceparent`, it should also export
its own span (as `scripts/demo.py` does through the collector's OTLP port 127.0.0.1:4318); otherwise
Jaeger marks the trace incomplete because the parent span is missing.

## Security model

- **Keys never enter the repo or the workflows.** `.env` is git-ignored. On start, the entrypoint
  renders the credentials from the environment, imports them into n8n's encrypted credential store,
  deletes the temporary file, and starts the n8n server **without** the secret variables, so a
  workflow expression (`$env.…`) cannot read an API key, bot token or MCP token.
- **Every entry point is authenticated**: the webhooks need the intake `X-API-Key`, approval resume
  URLs a separate reviewer key, the MCP server a Bearer token, Telegram approval links n8n's signature.
  Put the intake key in your form backend, not in browser JavaScript.
- **The model sees as little as possible.** It gets the company field and the message with PII
  replaced by placeholders. Name, email and phone stay out of the prompt and are taken from the
  validated form, so a manipulated model cannot change who the lead is.
- **Model output is data, not instructions.** The model has no tools; its JSON is checked against
  enums and ranges before anything is written; anything else is rejected and queued. The only agent
  write path (MCP `replay_dead_letter`) requires a human approval.
- **CRM writes are injection-safe.** Sheets values are written with `valueInputOption=RAW`; in both
  adapters values that start with `=`, `@`, tab or carriage return, and values that start with `+` or
  `-` but are not plain numbers or phone numbers, get a leading `'`.
- **Traces carry no personal data**: the lead span holds the lead key, labels, counts and timings.
- **Ports bind to 127.0.0.1.** Put n8n behind a reverse proxy with TLS before exposing the webhook.

## What it can and cannot do

- It **can** guarantee that an accepted lead is written once, or waits for a person, or sits in the
  DLQ with a reason and an alert, including after a hard kill (the sweeper queues it after
  `LEASE_SECONDS`, 300 s by default; leads waiting for approval after the approval timeout plus the
  lease). A lead swept while a slow execution is somehow still running
  could be processed twice; the CRM adapters' email dedupe then prevents a second record.
- Prompt-injection detection is **pattern-based** (five regex rules) plus the optional LLM check. It
  catches common phrasing, not every attack; the real protection is that the model has no tools and
  its output is schema-checked.
- PII masking is regex-based (n8n Guardrails patterns plus one for international numbers). It covers
  emails, phone numbers, card numbers, IBANs, US SSNs, IP addresses and crypto addresses; it does not
  detect names or postal addresses in free text.
- The webhook answers synchronously. The model step is bounded by `LLM_DEADLINE_SECONDS` (60 s);
  CRM retries can add up to about 40 s more. Give your reverse proxy a 120 s timeout.
- Approval timeouts are accurate to about a minute (n8n checks wait deadlines every 60 s), and an
  answer sent in the first second after the request can get 409 (retry).
- The CRM adapters were run against live Google Sheets (service account) and HubSpot (free account,
  `standard` property mode) for the key scenarios; the failure modes (429, 409 races, 5xx, lost
  responses) are only exercised against the mocks. The Telegram approval channel passed one live
  end-to-end approval (message, button press on a phone, one sheet row) and the mock-Bot-API tests;
  the approval link mode records no Telegram user identity, and the reviewer's phone must reach the
  n8n `WEBHOOK_URL`. The evaluation set is synthetic and small; treat the accuracy numbers
  as a regression signal, not a benchmark.
- One lead per request; no batch import. The Sheets adapter dedupes by email and never updates an
  existing row (it reports `exists`); HubSpot updates the existing contact.
- Data tables are created on start but not migrated: after changing columns or webhook paths, start
  from fresh volumes (`make clean`).
- Tested with SQLite and n8n's default regular mode on a single instance; queue mode with several
  workers has not been tested. OpenTelemetry tracing is a Preview feature in n8n.

## Repository layout

```
n8n/workflows/        generated workflow JSON (import these into any n8n 3.x)
n8n/code/             JavaScript for the six Code nodes
n8n/bootstrap/        container entrypoint: render credentials, import, publish, create data tables
tools/build_workflows.py   source of the workflow JSON (make workflows; CI checks it is up to date)
mocks/server.py       fault-injectable LLM, Google Sheets, HubSpot and Telegram Bot API mocks
tests/                acceptance suite (pytest, stdlib HTTP client, official MCP SDK)
eval/                 golden dataset and regression thresholds
obs/                  OpenTelemetry collector config
scripts/              test runner, report generator, evaluator, real-model smoke test, demo seeder
reports/              acceptance, evaluation and real-model smoke reports
docs/                 case study, research notes, demo script, trace screenshot
```

## License

MIT. Built on [n8n](https://n8n.io) (Sustainable Use License); this repo contains only workflow
definitions and test tooling, not n8n itself.
