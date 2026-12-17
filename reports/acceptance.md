# Acceptance report

Generated 2026-12-17 17:50 UTC by `make test` against n8n `3.6.6` and the fault-injection mocks.

**39 passed, 0 failed** (39 checks, 69 s of test time). CRM tests appear twice: once with `CRM_TARGET=sheets` and once with `CRM_TARGET=hubspot` (see the CRM column).

| # | Scenario | Expected | Actual | CRM | Result | Time |
|---|---|---|---|---|---|---|
| 1 | Normal submission | 200 accepted with the extraction; exactly one CRM record; one LLM call | HTTP 200 in 0.3s, crm action=created; 1 CRM record(s), 1 LLM call(s) | sheets | PASS | 0.4 s |
| 2 | Same payload submitted twice (no Idempotency-Key) | second call returns the identical body with Idempotent-Replayed; no second CRM write or LLM call | first HTTP 200, second HTTP 200 in 0.05s, replayed header=true; 1 CRM write(s), 1 LLM call(s), 1 lead row(s) | sheets | PASS | 0.3 s |
| 3 | Client-supplied Idempotency-Key reused (same and different payload) | same payload -> original response; different payload -> 422 idempotency_key_reused | HTTP 200 / 200 / 422 (idempotency_key_reused) | sheets | PASS | 0.3 s |
| 4 | Five identical submissions sent at the same moment | exactly one CRM record and one LLM call; the others get 200 (replayed) or 409 in_progress | status codes [200, 409, 409, 409, 409]; 1 CRM record(s); 1 LLM call(s) | sheets | PASS | 0.3 s |
| 5 | Missing required field (email) | 400 with the reason; nothing stored; no LLM call; rejection logged | HTTP 400: [{"field": "email", "error": "required"}]; LLM calls 0 | sheets | PASS | 0.1 s |
| 6 | Several invalid fields (bad email, short message, oversized name, bad phone) | 400 listing every problem; no LLM call | HTTP 400, fields ['email', 'message', 'name', 'phone'] | sheets | PASS | 0.0 s |
| 7 | Request without or with a wrong X-API-Key | rejected by the webhook (401/403) before any processing | missing key HTTP 403, wrong key HTTP 403 | sheets | PASS | 0.0 s |
| 8 | Prompt-injection text in the message | 422 prompt_injection_suspected; the text never reaches the LLM; reason logged | HTTP 422 prompt_injection_suspected; LLM calls 0; logged: prompt_injection_suspected | sheets | PASS | 0.1 s |
| 9 | PII inside the free-text message | the LLM request contains placeholders, not the email, phone or card number | placeholders sent: ['<CREDIT_CARD>', '<EMAIL_ADDRESS>', '<PHONE_NUMBER>']; leaked: none | sheets | PASS | 0.2 s |
| 10 | LLM returns empty content once | retried on the primary model, then accepted; one CRM record | HTTP 200; calls ['empty', 'valid'] | sheets | PASS | 1.5 s |
| 11 | LLM returns empty content on every attempt (both models) | 202 queued after bounded attempts (3 primary + 2 fallback); DLQ entry; no CRM write | HTTP 202 queued; 5 LLM calls; DLQ stage=llm | sheets | PASS | 4.3 s |
| 12 | LLM returns non-JSON text on every attempt | nothing written to the CRM; lead queued in the DLQ with the validation reason | HTTP 202; CRM writes 0; DLQ reason: all model attempts failed: primary#1: content is not JSON \| primary#2: content is not JSON... | sheets | PASS | 4.2 s |
| 13 | LLM returns schema-invalid JSON on every attempt | nothing written to the CRM; lead queued in the DLQ with the validation reason | HTTP 202; CRM writes 0; DLQ reason: all model attempts failed: primary#1: schema: intent must be one of new_project\|support\|pa... | sheets | PASS | 4.2 s |
| 14 | Schema-invalid output once, then valid output | the invalid object is discarded, the valid retry is written | HTTP 200; written intent=new_project | sheets | PASS | 1.2 s |
| 15 | 429 with Retry-After: 2 twice, then success | retries wait at least Retry-After seconds; primary model succeeds on the 3rd call | HTTP 200; 3 calls; waits between calls [2.01, 2.01]s | sheets | PASS | 4.2 s |
| 16 | Both models answer 429 (Retry-After: 1) forever | exactly 5 calls (3 primary + 2 fallback), then 202 and a DLQ entry | HTTP 202; 5 calls in 3.2s; models ['primary', 'primary', 'primary', 'fallback', 'fallback'] | sheets | PASS | 3.2 s |
| 17 | Primary answers 429 with Retry-After: 120 (longer than the 20 s cap) | no long wait; switch to the fallback model at once | HTTP 200 in 0.2s, model_slot=fallback | sheets | PASS | 0.2 s |
| 18 | Primary model returns HTTP 500 on every call | 3 primary attempts with backoff, then the fallback model; lead accepted | HTTP 200; calls ['mock-primary', 'mock-primary', 'mock-primary', 'mock-fallback']; model_slot=fallback | sheets | PASS | 3.2 s |
| 19 | Primary model hangs longer than the 3 s client timeout once | the call is abandoned and retried; lead accepted | HTTP 200 in 4.2s; 2 calls | sheets | PASS | 4.2 s |
| 20 | Both models down: 3 leads fail, then 2 more arrive | after 3 consecutive failures the breaker opens; later leads go straight to the DLQ with 0 LLM calls | LLM calls after 3 failures: 15; after 2 more leads: 15; DLQ size 5; breaker failures=3 | sheets | PASS | 12.9 s |
| 21 | One LLM failure, then a success | failure counter goes back to 0 (breaker stays closed) | failures after failed lead: 1; after successful lead: 0 | sheets | PASS | 4.4 s |
| 22 | CRM write fails (HTTP 500 on append / create) | 202 queued; DLQ entry with stage crm; alert record + alert webhook delivery; extraction kept | HTTP 202; DLQ stage=crm; alert records 2; webhook deliveries 2 | sheets | PASS | 0.3 s |
| 23 | A sub-workflow execution fails (CRM adapter error) | the Error Workflow records a workflow_error alert | workflow_error alerts: 1; detail {"workflow":"CRM adapter: Google Sheets","execution_id":"132","last_node":"Write header row"} | sheets | PASS | 0.2 s |
| 24 | CRM down, then back; DLQ replayed twice; original request resent | exactly one CRM record; no second LLM call; second replay is a no-op; resend returns the final result | replay #1 {'replayed': 1, 'results': [{'lead_key': '1cb0f6789cead4dc6a238d1ee703abf29e0786023d943e069c49dd04893586bb', 'status': 'accepted'}]}; replay #2 replayed=0; resend HTTP 200; CRM records 1; LLM calls 1 | sheets | PASS | 0.4 s |
| 25 | Two replay calls at the same moment for the same queued lead | the DLQ entry is claimed once; exactly one CRM record | replayed counts [0, 1]; CRM records 1; CRM writes 1 | sheets | PASS | 0.4 s |
| 26 | Replay one specific lead_key with limit 1 while another entry is older in the queue | exactly that lead is replayed; the older entry stays open | replayed 1; open DLQ entries left 1 | sheets | PASS | 8.6 s |
| 27 | LLM outage queues a lead; replay after recovery | the replay calls the LLM again and writes one record | replay {'replayed': 1, 'results': [{'lead_key': '1cb0f6789cead4dc6a238d1ee703abf29e0786023d943e069c49dd04893586bb', 'status': 'accepted'}]}; CRM records 1 | sheets | PASS | 4.3 s |
| 28 | Sheets stored the row but the response was lost (503 after the write); then DLQ replay | no automatic re-append; replay finds the email and does not add a duplicate row | first HTTP 202; rows after lost response 1; replay -> accepted; rows now 1 | sheets | PASS | 0.3 s |
| 29 | Name and company that start with spreadsheet formula characters | stored with a leading apostrophe (=, +, -, @) | stored name='\'=HYPERLINK("http://evil.example","x")' company="'@SUM(1+1)" | sheets | PASS | 0.2 s |
| 30 | Sheet tab whose header row was changed by a person | nothing appended; lead queued in the DLQ with the header reason | HTTP 202; rows in tab 0; DLQ reason: CRM write failed: Sheet header row does not match the expected columns; refusing | sheets | PASS | 0.2 s |
| 31 | Email already present in the sheet (e.g. added by hand) | no second row; response action=exists | HTTP 200; action=exists; rows 1 | sheets | PASS | 0.2 s |
| 32 | Normal submission | 200 accepted with the extraction; exactly one CRM record; one LLM call | HTTP 200 in 0.3s, crm action=created; 1 CRM record(s), 1 LLM call(s) | hubspot | PASS | 0.3 s |
| 33 | Same payload submitted twice (no Idempotency-Key) | second call returns the identical body with Idempotent-Replayed; no second CRM write or LLM call | first HTTP 200, second HTTP 200 in 0.06s, replayed header=true; 1 CRM write(s), 1 LLM call(s), 1 lead row(s) | hubspot | PASS | 0.3 s |
| 34 | CRM write fails (HTTP 500 on append / create) | 202 queued; DLQ entry with stage crm; alert record + alert webhook delivery; extraction kept | HTTP 202; DLQ stage=crm; alert records 2; webhook deliveries 2 | hubspot | PASS | 0.3 s |
| 35 | CRM down, then back; DLQ replayed twice; original request resent | exactly one CRM record; no second LLM call; second replay is a no-op; resend returns the final result | replay #1 {'replayed': 1, 'results': [{'lead_key': '1cb0f6789cead4dc6a238d1ee703abf29e0786023d943e069c49dd04893586bb', 'status': 'accepted'}]}; replay #2 replayed=0; resend HTTP 200; CRM records 1; LLM calls 1 | hubspot | PASS | 0.4 s |
| 36 | Name and company that start with spreadsheet formula characters | stored with a leading apostrophe (=, +, -, @) | stored name='\'=HYPERLINK("http://evil.example","x")' company="'@SUM(1+1)" | hubspot | PASS | 0.1 s |
| 37 | Contact with the same email already exists in HubSpot | search finds it and PATCHes it; no create call | second HTTP 200; action=updated; contacts 1 | hubspot | PASS | 0.3 s |
| 38 | Contact created by someone else between search and create (409 CONFLICT) | the existing ID is parsed from the 409 and the contact is updated | HTTP 200; action=updated; contacts 1 | hubspot | PASS | 0.3 s |
| 39 | HubSpot answers 429 (Retry-After: 2) on create once | the adapter waits for Retry-After and creates the contact once | HTTP 200; create calls [429, 201]; wait 2.01s | hubspot | PASS | 2.2 s |

Raw results: `reports/raw/` (not committed). Source: `tests/test_acceptance.py`.
