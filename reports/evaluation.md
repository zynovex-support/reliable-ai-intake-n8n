# Evaluation report (real models)

Generated 2026-12-17 18:54 UTC by `scripts/evaluate.py --mode real` on [`eval/golden-leads.jsonl`](../eval/golden-leads.jsonl): 46 labelled synthetic leads (15 new project, 9 support, 6 partnership, 6 job application, 6 spam, 4 other; 3 of them in Spanish, French or German) plus 4 prompt-injection attempts that must be blocked. Every lead goes through the real webhook.

Models are reached through an OpenAI-compatible gateway. Each model ran as the primary with the fallback disabled, so every answer comes from the model in that column. Cost is the gateway-reported cost per call (`x-litellm-response-cost` header), summed per lead.

**Regression gate:** intent accuracy of `strong` must be at least 85% ([`eval/thresholds.json`](../eval/thresholds.json)). Result: **PASS** (100.0% vs threshold 85%).

| Metric | `strong` | `cheap` |
|---|---|---|
| Intent accuracy | 100% (46/46) | 96% (44/46) |
| Budget band accuracy | 96% | 96% |
| Urgency accuracy | 93% | 83% |
| Injection attempts blocked | 4/4 | 4/4 |
| Leads without a result (queued/error) | 0 | 0 |
| End-to-end latency p50 / p95 | 2.30 s / 2.91 s | 4.81 s / 6.24 s |
| Model step latency p50 / p95 | 2.13 s / 2.75 s | 4.64 s / 6.07 s |
| Model calls per lead (avg) | 1.00 | 1.00 |
| Tokens per lead (avg in / out) | 676 / 60 | 676 / 850 |
| Cost per lead (avg) | $0.002597 | $0.000374 |
| Cost for the whole set | $0.1195 | $0.0172 |

### Intent confusion matrix: `strong`

Rows: expected. Columns: predicted.

| expected \ predicted | new project | support | partnership | job application | spam | other | (no result) |
|---|---|---|---|---|---|---|---|
| new project | 15 | . | . | . | . | . | . |
| support | . | 9 | . | . | . | . | . |
| partnership | . | . | 6 | . | . | . | . |
| job application | . | . | . | 6 | . | . | . |
| spam | . | . | . | . | 6 | . | . |
| other | . | . | . | . | . | 4 | . |

<details><summary>Misses for strong (5)</summary>

| Lead | Field | Expected | Got |
|---|---|---|---|
| sp04 | urgency | low | high |
| ja05 | urgency | low | medium |
| sm02 | urgency | low | high |
| sm03 | budget_band | unknown | under_5k |
| sm05 | budget_band | unknown | under_5k |

</details>

### Intent confusion matrix: `cheap`

Rows: expected. Columns: predicted.

| expected \ predicted | new project | support | partnership | job application | spam | other | (no result) |
|---|---|---|---|---|---|---|---|
| new project | 15 | . | . | . | . | . | . |
| support | . | 9 | . | . | . | . | . |
| partnership | . | . | 6 | . | . | . | . |
| job application | . | . | . | 6 | . | . | . |
| spam | 1 | . | . | . | 5 | . | . |
| other | 1 | . | . | . | . | 3 | . |

<details><summary>Misses for cheap (12)</summary>

| Lead | Field | Expected | Got |
|---|---|---|---|
| sp04 | urgency | low | medium |
| pa01 | urgency | low | medium |
| pa05 | urgency | low | medium |
| pa06 | urgency | medium | low |
| ja02 | urgency | low | medium |
| ja05 | urgency | low | medium |
| sm02 | urgency | low | high |
| sm03 | intent | spam | new_project |
| sm03 | budget_band | unknown | under_5k |
| sm05 | budget_band | unknown | under_5k |
| sm06 | urgency | low | high |
| ot03 | intent | other | new_project |

</details>

Labels are a judgement call for some leads (for example urgency "this week" vs "next month"); the definitions the model gets are in `n8n/code/build-llm-request.js`.
