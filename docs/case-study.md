# Case study: an AI intake step that cannot lose a lead

**Problem.** A client's n8n workflow sent website form submissions to Claude for extraction and wrote
the result to Google Sheets. Sometimes the AI node failed or returned an empty result and the whole
workflow broke: the lead was gone, nobody noticed, and nobody could say how often it happened.

**Goal.** Every accepted lead is either written to the CRM exactly once or sits in a dead-letter queue
with a reason and an alert. The model may be slow, wrong, rate-limited or down; the CRM may be down;
the same form may arrive twice; a person may type instructions to the AI into the form.

> Independent demo project, not client work. All data is synthetic.

## Failure modes, and what the workflow does about each

| Failure mode | What usually happens | What happens here | Proof |
|---|---|---|---|
| Model returns empty text, prose or JSON with wrong fields | node error, or garbage in the sheet | schema check in the workflow; bounded retries; fallback model; then DLQ | the "LLM returns ..." rows of the [acceptance report](../reports/acceptance.md) |
| 429 rate limit | n8n's OpenAI model node fails at once (it does not retry 429) | the call goes through an HTTP node; waits for `Retry-After` (capped), bounded | test "429 with Retry-After: 2 twice" |
| Model provider down | every lead fails slowly, the API gets hammered | after 3 failed leads a circuit breaker sends new leads straight to the DLQ | test "circuit breaker" |
| Duplicate or concurrent submissions | two rows, two model calls | idempotency claim in a Data Table (insert, then check the earliest row) | 5 concurrent identical requests -> 1 row |
| CRM down, or a lost response after a successful write | lead lost, or a duplicate row on retry | DLQ + alert; the Sheets append is never retried blindly; replay re-checks the email | tests "CRM write fails", "lost response" |
| n8n killed mid-run | lead stuck forever | lease sweeper moves it to the DLQ after `LEASE_SECONDS` | test "SIGKILL mid-processing" |
| Prompt injection, PII | raw text goes to the model | regex rules block (422), optional LLM check, PII masked before the call | tests "prompt injection", "PII masked" |
| A big deal or an unsure classification | written without review | waits for a human (Telegram buttons or a webhook, separate reviewer key); approve, reject, or time out / fail delivery to the DLQ | the approval rows (approve, reject, timeout, double click, typo, Bot API down) |

## Design in one paragraph

A webhook validates the form, runs n8n's Guardrails node (injection rules, PII masking), claims an
idempotency key in a Data Table and calls a *Process lead* sub-workflow. That sub-workflow checks a
circuit breaker, calls an OpenAI-compatible endpoint in an explicit loop (HTTP Request, validation,
Switch, Wait), and writes through a Sheets or HubSpot adapter. Every exit path either completes the
lead or upserts a DLQ row and raises an alert; a replay workflow claims DLQ rows before reprocessing
them. Everything is plain n8n: 15 workflows, 6 small Code nodes, no custom nodes. Details and the n8n
3.6.6 findings that shaped it are in the [research notes](research-notes.md).

## Proof

- **Fault injection.** A Python mock plays the LLM, Google Sheets, HubSpot and the Telegram Bot API,
  and can be told to return empty content, prose, schema-invalid JSON, 429 with `Retry-After`, 500,
  timeouts, 409 conflicts or "written but the response was lost". `make test` runs
  [every scenario](../reports/acceptance.md) from a clean stack in three phases (Sheets, HubSpot,
  Telegram approvals); CI runs the same script.
- **Real models.** [Fifty labelled synthetic leads](../eval/golden-leads.jsonl) through two real models
  behind an OpenAI-compatible gateway ([evaluation report](../reports/evaluation.md)): the larger model
  classified 46/46 intents correctly, the small one 44/46 at about a seventh of the cost per lead and
  twice the latency. All four injection attempts were blocked before any model call.
- **Tracing.** With the `obs` profile every lead is one trace: n8n's own workflow and node spans plus a
  summary span with the model, number of calls, fallback flag, latency, tokens and cost
  ([screenshot](trace-lead-fallback.png)).

## A failure the design caught on its own

The first real evaluation run of the small model returned **empty content for every lead**. The
request capped output at 400 tokens, and the small model is a reasoning model: it spent the whole
budget on hidden reasoning and answered nothing (`finish_reason=length`). The workflow did what it
was built for: each lead was retried three times, none was written, all 46 went to the dead-letter
queue with the reason "empty content", and after three failed leads the circuit breaker opened and
stopped calling the model. Nothing reached the CRM. The fix was one line (no output cap by default,
`LLM_MAX_TOKENS` optional) plus a clearer reason that now names the finish reason. Replaying the DLQ
after the fix would have recovered every lead.

## What it does not do

Detection of prompt injection is pattern-based (plus an optional LLM check); PII masking is
regex-based and misses names and postal addresses in free text; the CRM adapters were tested against
faithful mocks, not live Google or HubSpot accounts; approval timeouts are accurate to about a minute;
it runs on a single n8n instance with SQLite. See "What it can and cannot do" in the README.
