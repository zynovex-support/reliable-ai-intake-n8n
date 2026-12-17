# Demo script (60-90 seconds)

A screen recording plan for the portfolio walkthrough. Everything shown uses synthetic leads.

**Setup before recording** (about 2 minutes):

```bash
make obs        # test stack + OpenTelemetry collector + Jaeger
make demo       # seeds the scenario below; pauses 4 s between steps
```

Arrange three windows: a terminal running `make demo`, the n8n editor (http://localhost:5678, workflow
*Process lead*), and a browser tab with Jaeger (http://localhost:16686). For the Telegram shot, record it
separately with the `real` profile (`APPROVAL_CHANNEL=telegram`, your own bot token and chat ID, a public
`WEBHOOK_URL`) and a phone screen mirror; the test stack answers approvals through the webhook channel instead.

| Time | Shot | What to say (voice-over or caption) |
|---|---|---|
| 0:00-0:07 | README top: problem statement and the acceptance/eval numbers | "A website form sends leads to an LLM and then to Google Sheets. When the AI step fails, leads get lost. This version never loses one." |
| 0:07-0:15 | Terminal, step 1: normal lead -> 200 with intent, budget band, urgency; sheet row appears | "A normal lead: classified against a strict schema, written once." |
| 0:15-0:21 | Step 2: same form again -> same answer, `Idempotent-Replayed` | "Same form twice: same answer, no second row." |
| 0:21-0:27 | Step 3: injection text -> 422, zero model calls | "Prompt injection is blocked before the model sees it. Personal data is masked too." |
| 0:27-0:38 | Step 4: primary model returns 500 -> three attempts, fallback answers. Cut to n8n execution view of the retry loop | "Primary model down: bounded retries with backoff, then the fallback model. Rate limits wait for Retry-After." |
| 0:38-0:50 | Step 5: high-value lead held; Telegram message with Approve / Decline; tap Approve; row appears | "Big deals and low-confidence answers wait for a human. One tap in Telegram, and it's written exactly once." |
| 0:50-1:00 | Step 6-7: Sheets returns 503 -> 202 queued, alert; replay -> one row | "CRM down: the lead goes to a dead-letter queue with an alert. Replay writes it exactly once." |
| 1:00-1:10 | `reports/evaluation.md`: accuracy table and confusion matrix, strong vs cheap | "Fifty labelled synthetic leads, two models: accuracy, latency and cost per lead. CI fails if accuracy drops." |
| 1:10-1:20 | Jaeger: one complete trace (the form backend's root span, the n8n workflow spans and the `lead accepted` span (model, attempts, fallback, latency) | "Every lead is one trace: which model answered, how many attempts, how long it took." |
| 1:20-1:30 | `reports/acceptance.md` scrolled; closing card with repo name | "Every failure mode in this video is an automated test. Link in the description." |

Optional extra (if time allows): an MCP client (Claude Desktop or the MCP inspector) calling
`list_dead_letters` and `replay_dead_letter`, which answers `pending_approval` until a person approves.

Tips: set the terminal font to 16 pt or more, hide bookmarks, and keep the browser zoom at 110 %
so tables are readable in a 1080p recording.
