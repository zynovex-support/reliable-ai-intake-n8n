# Reliable AI intake for n8n

[![test](https://github.com/zynovex-support/reliable-ai-intake-n8n/actions/workflows/test.yml/badge.svg)](https://github.com/zynovex-support/reliable-ai-intake-n8n/actions/workflows/test.yml)

An n8n workflow set that sends website form leads to an LLM for classification and writes them to
Google Sheets or HubSpot **without silently dropping or corrupting a lead** when the model fails,
returns nothing, returns garbage, rate-limits you, or the CRM is down. Every failure mode is
reproduced by a fault-injection test suite.

> Independent demo project, not client work. All data is synthetic.

**Proof:** [acceptance report](reports/acceptance.md) (39 automated checks, both CRM targets) ·
[real-model smoke test](reports/real-smoke.md) (3 synthetic leads through a real OpenAI-compatible
gateway) · [research notes](docs/research-notes.md) (what n8n 3.6.6 can and cannot do, and why the
design looks like this).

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
  emails, phone numbers, card numbers and similar PII before any text reaches the model.
- **Strict structured extraction.** The model must return `intent`, `budget_band`, `urgency`,
  `summary` and `confidence` from fixed enums, enforced by the provider (`json_schema`, strict) and
  re-validated in the workflow. Name, email and company come from the form, never from the model.
- **Bounded retries and fallback.** Empty, non-JSON or schema-invalid output and 5xx/timeouts are
  retried with exponential backoff; **429 waits for `Retry-After`** (capped). After 3 primary
  attempts the fallback model gets 2 more. A 60 s deadline caps the model step: a retry is only
  scheduled if its wait plus a full request timeout still fits.
- **Circuit breaker.** After 3 consecutive leads fail at the model, new leads skip the model and go
  straight to the dead-letter queue for 5 minutes, instead of hammering a broken API.
- **Idempotency.** `Idempotency-Key` header, or a hash of the normalised payload. A duplicate gets
  the original response (`Idempotent-Replayed: true`) and causes no second model call or CRM write,
  also under concurrent requests.
- **Nothing lost.** Any failure after acceptance lands in a dead-letter queue (n8n Data Table) with
  stage, reason and attempt count, raises an alert (Data Table record + optional webhook), and the
  caller gets `202 queued`. A replay endpoint reprocesses the queue idempotently; each entry is
  claimed (`open` → `replaying`) before processing, so overlapping replay calls cannot double-process it.
- **Switchable CRM.** `CRM_TARGET=sheets` (header check, dedupe by email, append) or
  `CRM_TARGET=hubspot` (search by email, update or create, 409 and 429 handled). Both neutralise
  spreadsheet formulas (`=`, `+`, `-`, `@` get a leading `'`).

## Architecture

```mermaid
flowchart LR
    form([Website form]) -->|POST /webhook/leads<br/>X-API-Key| V[Validate input]
    V -->|invalid| R400[400 + reason]
    V --> G{Guardrails:<br/>injection?}
    G -->|match| R422[422 + logged]
    G --> M[Guardrails:<br/>mask PII]
    M --> I{Idempotency<br/>claim}
    I -->|duplicate| Rdup[original response]
    I --> P

    subgraph P [Process lead sub-workflow]
        direction LR
        CB{Circuit<br/>open?} -->|no| L[LLM call<br/>primary / fallback]
        L --> C{valid JSON<br/>+ schema?}
        C -->|retry: backoff or<br/>Retry-After| L
        C -->|ok| CRM{CRM_TARGET}
        CRM --> S[Sheets adapter]
        CRM --> H[HubSpot adapter]
    end

    CB -->|open| DLQ[(DLQ<br/>Data Table)]
    C -->|attempts exhausted| DLQ
    S & H -->|write failed| DLQ
    DLQ --> A[Alert record<br/>+ webhook]
    DLQ -.->|POST /webhook/dlq/replay| P
    S & H --> R200[200 + extraction]
    DLQ --> R202[202 queued]
```

Workflows (in `n8n/workflows/`, imported and published automatically on container start):

| Workflow | Role |
|---|---|
| `Lead intake (webhook)` | validation, guardrails, idempotency claim, HTTP responses |
| `Process lead (LLM + CRM)` | circuit breaker, LLM retry loop, schema check, CRM switch, DLQ |
| `CRM adapter: Google Sheets` / `CRM adapter: HubSpot` | one sub-workflow per target |
| `DLQ replay (webhook)` | reprocess open DLQ entries |
| `Raise alert`, `Error handler` | alert record + optional webhook; n8n Error Workflow for crashed executions |
| `Ops: setup, state, reset` | create data tables, inspect them, reset (test stack only) |

State lives in four n8n Data Tables: `raiin_leads` (one row per accepted lead, also the idempotency
record), `raiin_dlq`, `raiin_circuit`, `raiin_events` (rejections and alerts).

## Acceptance tests

`make test` starts the stack from scratch (`docker compose down -v`), runs the suite with
`CRM_TARGET=sheets`, restarts n8n with `CRM_TARGET=hubspot`, runs the CRM tests again, and writes
[`reports/acceptance.md`](reports/acceptance.md) (scenario, expected, actual, result, time). The mock
LLM, Sheets and HubSpot servers ([`mocks/server.py`](mocks/server.py), Python stdlib) record every
request, so the tests assert on what the model actually received and what the CRM actually stored.

| Scenario | Asserted outcome |
|---|---|
| Normal submit | 200, exactly one CRM record, one LLM call |
| Missing / invalid fields | 400 listing each problem, no LLM call, rejection logged |
| Duplicate submit; same `Idempotency-Key`; 5 concurrent identical requests | original response, one record, one LLM call; reused key with a different payload is 422 |
| Prompt injection in the message | 422, LLM never called, reason logged |
| PII in the message | model request contains `<EMAIL_ADDRESS>`, `<PHONE_NUMBER>`, `<CREDIT_CARD>`, not the values |
| LLM empty once / always | retry then success / 202 + DLQ after exactly 5 calls, nothing written |
| Non-JSON or schema-invalid output | never written to the CRM; DLQ reason names the problem |
| 429 with `Retry-After: 2` | waits ≥ 2 s between calls; bounded (5 calls) when it never recovers; `Retry-After` above the cap switches to the fallback at once |
| Primary model down (500) / timeout | 3 primary attempts then the fallback is used / call abandoned and retried |
| Circuit breaker | after 3 failed leads, the next 2 go to the DLQ with **0** model calls; resets after a success |
| CRM write fails | 202, DLQ entry (stage `crm`), alert record and alert webhook, error-workflow alert |
| DLQ replay | exactly one record after two replays; no second model call; original request then returns 200 |
| Two replay calls at the same time; targeted replay with `limit: 1` | entry claimed once, one record / the named lead is replayed regardless of queue position |
| Sheets: lost response after a successful append | no automatic re-append; replay finds the email, still one row |
| Sheets: header changed by a person / email already listed | refuses to write (DLQ) / no duplicate row |
| HubSpot: existing contact / 409 race / 429 | update instead of create / 409 becomes an update of the existing ID / waits for `Retry-After` |
| Formula injection in name and company | stored as `'=HYPERLINK(...)`, `'@SUM(1+1)` |

CI runs the same script on `ubuntu-latest` and uploads the report as an artifact.

## Quick start

Requirements: Docker with Compose v2, Python 3.10+ (for the test runner), `make`.

```bash
cp .env.example .env        # only needed for the real profile; the test profile has its own values
make test                   # clean stack, full suite, writes reports/acceptance.md (about 3 minutes)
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
| `GET /webhook/ops/state?table=leads\|dlq\|events\|circuit` | list a data table |
| `POST /webhook/ops/reset` | clear all tables; only when `RAIIN_ALLOW_RESET=true` (test stack) |

All require the `X-API-Key` header. Responses: `200 accepted` (with extraction and CRM record),
`202 queued` (in the DLQ, will be replayed), `400` validation, `409` duplicate still in progress
(`Retry-After: 5`), `422` prompt injection or reused idempotency key, `403` bad API key.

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

Retry policy, deadline and breaker thresholds are environment variables too (see
[`.env.example`](.env.example)). Then `make real-up`, and `make real-smoke` to send three synthetic
leads and write `reports/real-smoke.md`. If the endpoint hostname only resolves on the host (VPN or
private DNS), set `LLM_EXTRA_HOST=name:ip`.

### CRM target

`CRM_TARGET=sheets` or `CRM_TARGET=hubspot`, then restart (`make real-up`). Both adapters were tested
only against the mocks in this repo; they have not been run against a live Google or HubSpot account.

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
and add these custom contact properties (single-line text is enough): `raiin_lead_id`,
`raiin_intent`, `raiin_budget_band`, `raiin_urgency`, `raiin_summary`, `raiin_confidence`,
`raiin_needs_review`. HubSpot rejects unknown properties, and so does the mock.

```dotenv
CRM_TARGET=hubspot
HUBSPOT_ACCESS_TOKEN=pat-...
```

## Security model

- **Keys never enter the repo or the workflows.** `.env` is git-ignored. On start, the entrypoint
  renders the credentials from the environment, imports them into n8n's encrypted credential store,
  deletes the temporary file, and starts the n8n server **without** the secret variables, so a
  workflow expression (`$env.…`) cannot read an API key.
- **The webhook requires `X-API-Key`** (n8n Header Auth credential). Put the key in your form
  backend, not in browser JavaScript.
- **The model sees as little as possible.** It gets the company field and the message with PII
  replaced by placeholders. Name, email and phone stay out of the prompt and are taken from the
  validated form, so a manipulated model cannot change who the lead is.
- **Model output is data, not instructions.** The model has no tools; its JSON is checked against
  enums and ranges before anything is written; anything else is rejected and queued.
- **CRM writes are injection-safe.** Sheets values are written with `valueInputOption=RAW`, and
  values that start with `=`, `+`, `-`, `@`, tab or carriage return get a leading `'` in both
  adapters (so a phone number such as `+1 555…` is stored as `'+1 555…`).
- **Ports bind to 127.0.0.1.** Put n8n behind a reverse proxy with TLS before exposing the webhook.

## What it can and cannot do

- It **can** guarantee that an accepted lead is either written once or sits in the DLQ with a reason
  and an alert. It **cannot** recover a lead if n8n itself is killed mid-execution: that lead stays
  `processing` in `raiin_leads` (duplicates get 409), the Error Workflow does not fire, and the
  replay endpoint does not pick it up yet (it only reads open DLQ entries). Sweeping stale
  `processing`/`replaying` rows back into the DLQ is planned.
- Prompt-injection detection is **pattern-based** (five regex rules). It catches common phrasing,
  not every attack; the real protection is that the model has no tools and its output is
  schema-checked. n8n's LLM-based jailbreak check can be added at the cost of a second model call.
- PII masking is regex-based (n8n Guardrails patterns). It covers emails, phone numbers, card
  numbers, IBANs, US SSNs, IP addresses and crypto addresses; it does not detect names or postal
  addresses in free text.
- The webhook answers synchronously. The model step is bounded by `LLM_DEADLINE_SECONDS` (60 s);
  CRM retries can add up to about 40 s more in the worst case (HubSpot `Retry-After` waits, Sheets
  read retries). Give your reverse proxy a 120 s timeout, or lower the deadline.
- Stopping the container waits up to 120 s for running executions to finish. A hard kill (OOM,
  power loss) mid-execution can still leave a lead in `processing` or a DLQ entry in `replaying`.
- One lead per request; no batch import. The Sheets adapter dedupes by email and never updates an
  existing row (it reports `exists`); HubSpot updates the existing contact.
- Tested with SQLite and n8n's default regular mode on a single instance; queue mode with several
  workers has not been tested.

## Repository layout

```
n8n/workflows/        generated workflow JSON (import these into any n8n 3.x)
n8n/code/             JavaScript for the four Code nodes (validation, LLM request/response, CRM record)
n8n/bootstrap/        container entrypoint: render credentials, import, publish, create data tables
tools/build_workflows.py   source of the workflow JSON (make workflows; CI checks it is up to date)
mocks/server.py       fault-injectable LLM, Google Sheets and HubSpot mocks
tests/                acceptance suite (pytest, stdlib HTTP client)
scripts/              test runner, report generator, real-model smoke test
reports/              acceptance report and real-model smoke transcript
docs/research-notes.md     verified n8n 3.6.6 capabilities and design findings
```

## License

MIT. Built on [n8n](https://n8n.io) (Sustainable Use License); this repo contains only workflow
definitions and test tooling, not n8n itself.
