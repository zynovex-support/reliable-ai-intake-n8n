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
