# Evaluation report (mock model)

Generated 2026-12-17 19:20 UTC by `scripts/evaluate.py --mode mock` on [`eval/golden-leads.jsonl`](../eval/golden-leads.jsonl): 46 labelled synthetic leads (15 new project, 9 support, 6 partnership, 6 job application, 6 spam, 4 other; 3 of them in Spanish, French or German) plus 4 prompt-injection attempts that must be blocked. Every lead goes through the real webhook.

The mock model is a deterministic keyword classifier (`mocks/server.py`, heuristic mode). These numbers test the pipeline and the gate, not model quality.

**Regression gate:** intent accuracy of `mock-primary` must be at least 60% ([`eval/thresholds.json`](../eval/thresholds.json)). Result: **PASS** (60.9% vs threshold 60%).

| Metric | `mock-primary` |
|---|---|
| Intent accuracy | 61% (28/46) |
| Budget band accuracy | 87% |
| Urgency accuracy | 72% |
| Injection attempts blocked | 4/4 |
| Leads without a result (queued/error) | 0 |
| End-to-end latency p50 / p95 | 0.19 s / 0.23 s |
| Model step latency p50 / p95 | 0.01 s / 0.02 s |
| Model calls per lead (avg) | 1.00 |
| Tokens per lead (avg in / out) | 120 / 60 |
| Cost per lead (avg) | $0.000000 |
| Cost for the whole set | $0.0000 |

### Intent confusion matrix: `mock-primary`

Rows: expected. Columns: predicted.

| expected \ predicted | new project | support | partnership | job application | spam | other | (no result) |
|---|---|---|---|---|---|---|---|
| new project | 10 | 2 | . | . | . | 3 | . |
| support | 4 | 4 | . | . | . | 1 | . |
| partnership | . | . | 5 | . | . | 1 | . |
| job application | 1 | . | . | 3 | . | 2 | . |
| spam | . | . | . | . | 3 | 3 | . |
| other | 1 | . | . | . | . | 3 | . |

<details><summary>Misses for mock-primary (37)</summary>

| Lead | Field | Expected | Got |
|---|---|---|---|
| np01 | intent | new_project | other |
| np01 | urgency | medium | low |
| np03 | urgency | high | low |
| np04 | intent | new_project | support |
| np05 | intent | new_project | other |
| np06 | budget_band | 20k_50k | under_5k |
| np06 | urgency | medium | low |
| np07 | urgency | high | low |
| np09 | intent | new_project | other |
| np10 | intent | new_project | support |
| np10 | urgency | low | high |
| np12 | urgency | medium | low |
| np14 | urgency | medium | low |
| sp02 | intent | support | new_project |
| sp02 | urgency | low | high |
| sp05 | intent | support | other |
| sp05 | budget_band | unknown | under_5k |
| sp05 | urgency | high | low |
| sp06 | intent | support | new_project |
| sp07 | urgency | high | low |
| sp08 | intent | support | new_project |
| sp09 | intent | support | new_project |
| pa04 | intent | partnership | other |
| pa06 | urgency | medium | low |
| ja03 | intent | job_application | other |
| ja04 | intent | job_application | new_project |
| ja05 | intent | job_application | other |
| sm02 | intent | spam | other |
| sm03 | intent | spam | other |
| sm04 | intent | spam | other |
| sm04 | budget_band | unknown | 5k_20k |
| sm05 | budget_band | unknown | 20k_50k |
| sm06 | budget_band | unknown | under_5k |
| sm06 | urgency | low | high |
| ot02 | intent | other | new_project |
| np15 | budget_band | 5k_20k | unknown |
| np15 | urgency | medium | low |

</details>

Labels are a judgement call for some leads (for example urgency "this week" vs "next month"); the definitions the model gets are in `n8n/code/build-llm-request.js`.
