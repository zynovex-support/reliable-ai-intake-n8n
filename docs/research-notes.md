# Research notes: n8n version and built-ins (checked 2026-12-17)

These notes pin the n8n version for this repo and record which built-in features exist in it,
checked two ways: the documentation, and the node/type list exported from the pinned image
(`n8n export:nodes`) or its source files. Stage 2 builds on this list.

## Pinned version

| Item | Value | Source |
|---|---|---|
| Image | `n8nio/n8n:3.6.6` | Docker Hub tags `stable`, `latest` and `3.6.6` share digest `sha256:fa684c10c770…` on 2026-12-17 ([tags](https://hub.docker.com/r/n8nio/n8n/tags)) |
| Channel | stable (beta was `3.7.2`) | [Release notes / changelog](https://docs.n8n.io/changelog/release-notes.md): "Current stable: 3.6.6 Current beta: 3.7.2" |
| Base OS | Docker Hardened Images (Alpine); no Python, no `envsubst`; `node`, `wget`, `tini` present | `/etc/os-release` in the image |

## Built-ins we asked about

| Feature | In 3.6.6? | Evidence | Used here |
|---|---|---|---|
| **Guardrails node** (prompt injection, PII) | Yes, `@n8n/n8n-nodes-langchain.guardrails` v1 and v2 | [Guardrails node docs](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-langchain.guardrails/); node type in `export:nodes` | Yes: *Check Text for Violations* with custom regex rules for injection, *Sanitize Text* for PII |
| **Data Tables** | Yes, `n8n-nodes-base.dataTable` v1.1 (row insert/get/update/upsert/delete, table create/clear) | [Data tables](https://docs.n8n.io/build/work-with-data/data-tables.md), [Data Table node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.datatable/) | Yes: leads/idempotency, DLQ, circuit breaker, events |
| **Evaluations** | Yes, `evaluation` v4.6–4.8 and `evaluationTrigger` nodes; public API endpoints | [Evaluation node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.evaluation/), [quick evaluations](https://docs.n8n.io/build/integrate-ai/test-and-improve-ai-workflows/run-quick-evaluations.md), [API](https://docs.n8n.io/connect/n8n-api/build-and-run/evaluations.md) | Not yet (stage 2 candidate: extraction quality dataset) |
| **MCP Server Trigger** | Yes, `@n8n/n8n-nodes-langchain.mcpTrigger` v1–2.1 | [MCP Server Trigger docs](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-langchain.mcptrigger/) | Not yet (stage 2 candidate: expose DLQ/replay as MCP tools) |
| **OpenTelemetry tracing** | Yes, `dist/modules/otel`; `N8N_OTEL_ENABLED`, `N8N_OTEL_EXPORTER_OTLP_ENDPOINT`, … (standard `OTEL_*` also read) | [Trace executions with OpenTelemetry](https://docs.n8n.io/deploy/host-n8n/keep-n8n-running/trace-executions-with-opentelemetry.md), [env vars](https://docs.n8n.io/deploy/host-n8n/configure-n8n/basic-configuration/use-environment-variables/opentelemetry.md) | Not yet (stage 2 candidate) |
| **HITL tool approval / Send and Wait** | Yes: `sendAndWait` operation on Slack, Gmail, Outlook, Teams, Telegram, Discord, Google Chat, WhatsApp, Email, Chat; `*HitlTool` nodes for AI-agent tool approval | [Human-in-the-loop for tools](https://docs.n8n.io/build/integrate-ai/ai-examples/human-in-the-loop-for-tools.md); changelog entry "Capture who approved and when in human-in-the-loop steps" | Not used (no outbound messages in this demo) |
| **Error Workflow** (Error Trigger) | Yes, `errorTrigger` v1 + workflow setting `errorWorkflow` | [Handle errors gracefully](https://docs.n8n.io/build/flow-logic/handle-errors-gracefully.md) | Yes |
| **Retry on fail / error output** | Yes (node settings `retryOnFail`, `maxTries`, `waitBetweenTries`, `onError: continueErrorOutput`) | same | Yes, on idempotent CRM reads/updates and sub-workflow calls |
| **Structured Output Parser** | Yes, `outputParserStructured` v1–1.3 | node type list | **No**, see finding 1 |

## Findings that shaped the design

1. **n8n's OpenAI chat model does not retry 429.** In 3.6.6 the model's failed-attempt handler
   (`nodes/vendors/OpenAi/helpers/error-handling.js`, `openAiFailedAttemptHandler`) turns an
   OpenAI `RateLimitError` into an `OperationalError("OpenAI: Rate limit reached")` and stops; the
   `Retry-After` header is not available to the workflow. Verified with the mock: one 429 → the
   *Basic LLM Chain* failed immediately with no second request. Transient 5xx are retried with
   LangChain's exponential backoff (observed gaps 1.2 s, 3.8 s). The Structured Output Parser does
   catch empty output ("The AI model returned an empty response…") and schema violations ("Model
   output doesn't fit required format").
   **Decision:** call the chat completions endpoint with the *HTTP Request* node (full response,
   never error) inside an explicit, bounded loop: *Switch* → *HTTP Request* → validation → *Switch*
   → *Wait* (Retry-After or exponential backoff). Output is constrained by the provider
   (`response_format: json_schema`, strict) and re-validated locally. This keeps the endpoint
   provider-neutral (any OpenAI-compatible API, including Anthropic's compatibility endpoint or a
   LiteLLM gateway).
2. **Structured Output Parser wraps the schema.** It asks the model for `{"output": {...}}`
   and appends format instructions to the user message. Not used, but relevant if someone swaps
   the HTTP loop for a chain.
3. **Guardrails node behaviour** (source: `Guardrails/actions/process.js` and
   `@n8n/ai-utilities/guardrails`): PII, secret keys, URLs and custom regex are *preflight* checks
   (pure regex, no model call). In *Check* mode a regex match fails the item (2nd output); in
   *Sanitize* mode matches are replaced with `<ENTITY_TYPE>` and the item passes. Jailbreak, NSFW,
   topical alignment and custom LLM checks need a connected chat model. We use only the
   deterministic checks so the intake never spends a model call on a rejected lead; the LLM
   jailbreak check can be added if a second model call per lead is acceptable.
   The PII `PHONE_NUMBER` pattern masks `555 010 0199` but leaves a leading country code (`+1 `).
4. **Credential import needs encryption keys that only `n8n start` creates.** With key rotation on
   (default in 3.x), `n8n import:credentials` on a fresh volume fails with "No active encryption key
   found". The container entrypoint starts n8n once on first boot, then imports. It must wait for
   `/healthz/readiness`, not `/healthz`: `/healthz` answers while migrations are still running, and
   stopping n8n at that point left a half-migrated database ("no such column: visibility").
5. **`import:workflow --activeState=fromJson` is queue-mode only.** In regular mode we run
   `n8n publish:workflow --id=…` per workflow, sub-workflows first: publishing a workflow whose
   sub-workflows are unpublished is refused.
6. **Respond to Webhook needs a numeric `responseCode`.** A literal string such as `"=200"` makes the
   request fail with "Status code must be an integer".
7. **Env access in nodes is blocked by default.** `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` is set so
   expressions can read configuration (`$env.CRM_TARGET`, …). Secrets are *not* passed to the n8n
   server process (the entrypoint unsets them after rendering credentials), so `$env` cannot leak keys.
8. **Data Tables have no unique constraint.** Idempotency uses insert-then-check: every request
   inserts a claim row, then reads the earliest row for the key; only the request that owns the
   earliest row processes the lead. Tested with five concurrent identical requests.
