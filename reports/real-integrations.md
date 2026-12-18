# Real integrations

Runs of `scripts/real_integrations.py` against real services. Each section is replaced by the latest run for that CRM.

## Google Sheets (run 2026-12-18 03:35 UTC)

Real model behind an OpenAI-compatible gateway, real Google Sheets API (`CRM_TARGET=sheets`). Results were read back from the Google Sheets API. Identifiers (spreadsheet ID, portal ID, contact IDs) and keys are not recorded.

| Scenario | Expected | Actual | Result |
|---|---|---|---|
| Normal lead, real model, real CRM | 200 accepted; exactly one record with the extracted intent | HTTP 200 accepted in 13.5s (model strong, 1 call); 1 record(s), intent new_project | PASS |
| Same request again (same Idempotency-Key) | original response, no second write | HTTP 200 in 0.06s, same body: True; 1 record(s) | PASS |
| New message from the same email (new request) | no duplicate record; adapter reports `exists` | HTTP 200, crm action exists; 1 record(s) | PASS |
| Formula injection in name and company | stored as text with a leading apostrophe; phone kept as typed; no cell evaluates as a formula | HTTP 200; name '\'=HYPERLINK("http://evil'..., company "'-2+3+cmd¦' /C"..., phone '+1 555 010 0177'; formula cells in the sheet: 0 | PASS |
| Header row changed by a person | nothing appended; lead queued in the DLQ with the reason | HTTP 202 queued; rows unchanged (2); DLQ: CRM write failed: Sheet header row does not match the expect... | PASS |
| Header restored, DLQ replayed | the queued lead is written exactly once | replay HTTP 200, results ['accepted']; 3 records now | PASS |

Final contents read back from Google Sheets (synthetic data):

| Name | Email | Company | Phone | Intent | Budget Band | Urgency | Confidence |
|---|---|---|---|---|---|---|---|
| Ana Silva | ana.silva@example.com | Silva Physiotherapy | +1 555 010 0142 | new_project | 5k_20k | medium | 0.98 |
| '=HYPERLINK("http://evil.example","click") | formula.test@example.com | '-2+3+cmd¦' /C calc'!A0 | +1 555 010 0177 | new_project | 5k_20k | medium | 0.98 |
| Header Check | header.check@example.com | Check Ltd | +1 555 010 0142 | new_project | 5k_20k | medium | 0.98 |

## HubSpot (run 2026-12-18 03:46 UTC)

Real model behind an OpenAI-compatible gateway, real HubSpot API (`CRM_TARGET=hubspot`). Results were read back from the HubSpot API. Identifiers (spreadsheet ID, portal ID, contact IDs) and keys are not recorded.

- `HUBSPOT_PROPERTY_MODE=standard`: the token cannot create properties, so the extraction goes into the default `message` property, tagged `[raiin] lead <key>`
- demo contacts archived before the run (tagged by raiin_lead_id, @example.com): 0

| Scenario | Expected | Actual | Result |
|---|---|---|---|
| Normal lead, real model, real CRM | 200 accepted; exactly one record with the extracted intent | HTTP 200 accepted in 5.3s (model strong, 1 call); 1 record(s), intent new_project | PASS |
| Same request again (same Idempotency-Key) | original response, no second write | HTTP 200 in 0.08s, same body: True; 1 record(s) | PASS |
| New message from the same email (new request) | no duplicate record; adapter reports `updated` | HTTP 200, crm action updated; 1 record(s) | PASS |
| Formula injection in name and company | stored as text with a leading apostrophe; phone kept as typed; values stored verbatim | HTTP 200; name '\'=HYPERLINK("http://evil'..., company "'-2+3+cmd¦' /C"..., phone '+1 555 010 0177' | PASS |

Final contents read back from HubSpot (synthetic data):

| Name | Email | Company | Phone | Intent |
|---|---|---|---|---|
| Ana Silva | ana.silva@example.com | Silva Physiotherapy | +1 555 010 0142 | new_project |
| '=HYPERLINK("http://evil.example","click") | formula.test@example.com | '-2+3+cmd¦' /C calc'!A0 | +1 555 010 0177 | new_project |

## Telegram approval (run 2026-12-18 04:08-04:09 UTC)

Real model, real Telegram Bot API, real Google Sheet. A high-value synthetic lead (stated budget about
$80k) was submitted through the intake webhook; n8n's Telegram Send-and-Wait posted an approval
message to the reviewer's chat, and the reviewer pressed **Approve** on a phone. Bot token, chat ID,
spreadsheet ID and hosts are not recorded.

| Step | Result |
|---|---|
| Intake response | HTTP 202 `pending_approval`; extraction `new_project`, `over_50k`, `high`, confidence 0.98 (model `strong`, 1 call) |
| Approval message | delivered (Telegram call succeeded, no delivery error, execution waiting); first line `[DEMO] Reliable AI Intake — approval request, synthetic data`, buttons Approve / Decline |
| Requested at | 2026-12-18T04:08:51Z |
| Responded at (`raiin_approvals.responded_at`) | 2026-12-18T04:09:25Z, decision `approve`, channel `telegram` |
| Approver identity | `telegram` (button links carry no user identity; n8n's Slack/Telegram "Advanced Interactivity" mode records the user but needs a public HTTPS URL) |
| CRM write | one run of the Google Sheets adapter; the sheet holds the Fernhill Logistics row exactly once |
| Lead status | `done`, `approved_at` 2026-12-18T04:09:25Z |

Row read back from the Google Sheets API:

| Name | Email | Company | Intent | Budget Band | Urgency | Confidence | Needs Review |
|---|---|---|---|---|---|---|---|
| Priya Raman | priya.raman@example.org | Fernhill Logistics | new_project | over_50k | high | 0.98 | no |

The approval links pointed at the n8n host on the local network (`WEBHOOK_URL` on a LAN address, the
phone on the same Wi-Fi) for the duration of this test; n8n is bound to 127.0.0.1 again afterwards.
