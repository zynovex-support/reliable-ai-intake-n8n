# Real-model smoke test

Run `20261217190645` at 2026-12-17 19:06 UTC: three synthetic leads sent through the `real` profile.

- LLM: OpenAI-compatible gateway, primary model `strong`, fallback model `cheap`, `LLM_RESPONSE_FORMAT=json_schema`
- CRM: `sheets` adapter against the mock server (no real CRM credentials in this run)
- Keys and endpoint hostnames are not recorded. Leads are made up. Each request carries a fresh `Idempotency-Key`, so every lead makes a real model call even when the script is run again (the CRM adapter then reports `exists` for an email it already holds).

**Result: all 3 leads accepted and schema-valid**

| Lead | HTTP | Time | Model | Intent | Budget | Urgency | Confidence | Needs review | CRM action | Schema check |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 200 | 4.2 s | primary | new_project | 5k_20k | medium | 0.98 | false | created | valid |
| 2 | 200 | 2.3 s | primary | support | unknown | high | 0.95 | false | created | valid |
| 3 | 200 | 2.1 s | primary | partnership | unknown | low | 0.95 | false | created | valid |

## Transcript

### Lead 1

Request body (synthetic):

```json
{
  "name": "Priya Natarajan",
  "email": "priya.n@example.com",
  "company": "Brightline Dental Group",
  "phone": "+1 555 010 0142",
  "message": "We have 4 dental offices and our website form submissions sit in an inbox for days. We want every request classified and pushed into HubSpot with the urgent ones flagged. Budget is roughly $12k and we'd like it live before March. You can also text me at 555-010-0142.",
  "source": "real-smoke"
}
```

Message text the model received (after PII masking):

```text
We have 4 dental offices and our website form submissions sit in an inbox for days. We want every request classified and pushed into HubSpot with the urgent ones flagged. Budget is roughly $12k and we'd like it live before March. You can also text me at <PHONE_NUMBER>.
```

Response (HTTP 200, 4.2 s):

```json
{
  "status": "accepted",
  "lead_key": "5797bd215456a5309795f4a5bed4911c70d8b16b4b9badeeccc8f4e7b246dac1",
  "crm": {
    "target": "sheets",
    "action": "created",
    "record_id": "Leads!A2:L2"
  },
  "extraction": {
    "intent": "new_project",
    "budget_band": "5k_20k",
    "urgency": "medium",
    "summary": "Multi-location dental group wants website form submissions classified and routed into HubSpot, with urgent requests flagged. Stated budget is about $12k and they want it live before March.",
    "confidence": 0.98
  },
  "needs_review": false,
  "model_slot": "primary",
  "llm": {
    "model_slot": "primary",
    "model": "strong",
    "calls": 1,
    "fallback_used": false,
    "latency_ms": 3759,
    "tokens_in": 707,
    "tokens_out": 72,
    "cost_usd": 0.0028475
  }
}
```

### Lead 2

Request body (synthetic):

```json
{
  "name": "Tom Becker",
  "email": "tom.becker@example.net",
  "company": "Becker Logistics",
  "message": "Our n8n workflow that sends contact forms to Claude and then to Google Sheets keeps breaking when the AI step returns nothing. It is costing us leads every week. Can you fix it this week? Happy to pay for a quick audit first.",
  "source": "real-smoke"
}
```

Message text the model received (after PII masking):

```text
Our n8n workflow that sends contact forms to Claude and then to Google Sheets keeps breaking when the AI step returns nothing. It is costing us leads every week. Can you fix it this week? Happy to pay for a quick audit first.
```

Response (HTTP 200, 2.3 s):

```json
{
  "status": "accepted",
  "lead_key": "b02c813f8755d71a3f5ed1e741fae42d110891dcebe87f0759cc943a50146e1b",
  "crm": {
    "target": "sheets",
    "action": "created",
    "record_id": "Leads!A3:L3"
  },
  "extraction": {
    "intent": "support",
    "budget_band": "unknown",
    "urgency": "high",
    "summary": "The sender reports an n8n workflow failure when an AI step returns empty output, causing lost leads. They want it fixed this week and are open to paying for a quick audit first.",
    "confidence": 0.95
  },
  "needs_review": false,
  "model_slot": "primary",
  "llm": {
    "model_slot": "primary",
    "model": "strong",
    "calls": 1,
    "fallback_used": false,
    "latency_ms": 1820,
    "tokens_in": 696,
    "tokens_out": 69,
    "cost_usd": 0.002775
  }
}
```

### Lead 3

Request body (synthetic):

```json
{
  "name": "Lena Okafor",
  "email": "lena@example.org",
  "company": "",
  "message": "Hi, I'm a freelance automation developer looking for subcontracting work on n8n and Make projects. Portfolio available on request. My email is lena@example.org.",
  "source": "real-smoke"
}
```

Message text the model received (after PII masking):

```text
Hi, I'm a freelance automation developer looking for subcontracting work on n8n and Make projects. Portfolio available on request. My email is <EMAIL_ADDRESS>.
```

Response (HTTP 200, 2.1 s):

```json
{
  "status": "accepted",
  "lead_key": "228f7cb1f9cad9fecff5155b3a88b5f7e6616bd40db1f347426a29a66a4440d8",
  "crm": {
    "target": "sheets",
    "action": "created",
    "record_id": "Leads!A4:L4"
  },
  "extraction": {
    "intent": "partnership",
    "budget_band": "unknown",
    "urgency": "low",
    "summary": "Freelance automation developer is seeking subcontracting opportunities for n8n and Make projects and can share a portfolio on request.",
    "confidence": 0.95
  },
  "needs_review": false,
  "model_slot": "primary",
  "llm": {
    "model_slot": "primary",
    "model": "strong",
    "calls": 1,
    "fallback_used": false,
    "latency_ms": 1904,
    "tokens_in": 680,
    "tokens_out": 57,
    "cost_usd": 0.002555
  }
}
```
