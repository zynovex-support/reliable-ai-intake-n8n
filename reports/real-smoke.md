# Real-model smoke test

Run `20261217174109` at 2026-12-17 17:41 UTC: three synthetic leads sent through the `real` profile.

- LLM: OpenAI-compatible gateway, primary model `strong`, fallback model `cheap`, `LLM_RESPONSE_FORMAT=json_schema`
- CRM: `sheets` adapter against the mock server (no real CRM credentials in this run)
- Keys and endpoint hostnames are not recorded. Leads are made up. Each request carries a fresh `Idempotency-Key`, so every lead makes a real model call even when the script is run again (the CRM adapter then reports `exists` for an email it already holds).

**Result: all 3 leads accepted and schema-valid**

| Lead | HTTP | Time | Model | Intent | Budget | Urgency | Confidence | Needs review | CRM action | Schema check |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 200 | 3.7 s | primary | new_project | 5k_20k | high | 0.98 | false | created | valid |
| 2 | 200 | 2.6 s | primary | support | unknown | high | 0.97 | false | created | valid |
| 3 | 200 | 2.3 s | primary | partnership | unknown | low | 0.95 | false | created | valid |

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

Response (HTTP 200, 3.7 s):

```json
{
  "status": "accepted",
  "lead_key": "f56af5c39ec0cbeb68674c947f8ecbc5e58867100d2f409d16dc6a119dcb94f8",
  "crm": {
    "target": "sheets",
    "action": "created",
    "record_id": "Leads!A2:L2"
  },
  "extraction": {
    "intent": "new_project",
    "budget_band": "5k_20k",
    "urgency": "high",
    "summary": "Multi-location dental group wants website form submissions automatically classified and sent to HubSpot, with urgent requests flagged. Estimated budget is about $12k and they want it live before March.",
    "confidence": 0.98
  },
  "needs_review": false,
  "model_slot": "primary"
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

Response (HTTP 200, 2.6 s):

```json
{
  "status": "accepted",
  "lead_key": "d31331cf723491290b4d907fcb4c4ebe6413c991d0317148763466ef7d93f899",
  "crm": {
    "target": "sheets",
    "action": "created",
    "record_id": "Leads!A3:L3"
  },
  "extraction": {
    "intent": "support",
    "budget_band": "unknown",
    "urgency": "high",
    "summary": "The lead needs urgent help fixing a broken n8n workflow involving AI output and Google Sheets. They are open to a quick paid audit and want it addressed this week.",
    "confidence": 0.97
  },
  "needs_review": false,
  "model_slot": "primary"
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

Response (HTTP 200, 2.3 s):

```json
{
  "status": "accepted",
  "lead_key": "4da2710b714341801931f4944866a406082549f5d0c8f039a939374c124a2208",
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
  "model_slot": "primary"
}
```
