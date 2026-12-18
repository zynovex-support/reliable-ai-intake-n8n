#!/usr/bin/env python3
"""Run the key acceptance scenarios against a REAL CRM (Google Sheets or HubSpot) and the real model.

Needs the `real` profile running with `.env` pointing at the real CRM. Results are read back from the
CRM's own API, not from n8n. Writes reports/real-integrations.md (IDs and secrets are not recorded).

    GOOGLE_SA_KEY_FILE=/path/sa.json python3 scripts/real_integrations.py --crm sheets
    HUBSPOT_TOKEN=pat-... python3 scripts/real_integrations.py --crm hubspot

Sheets: the script CLEARS the configured tab first, so point it at a demo spreadsheet only.
HubSpot: the script archives the contacts with the synthetic emails it uses before it starts, and
creates the raiin_* custom contact properties if they are missing.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
N8N = os.environ.get("RAIIN_N8N_URL", "http://127.0.0.1:5678")
OUT = ROOT / "reports" / "real-integrations.md"
RUN = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
EMAILS = ["ana.silva@example.com", "formula.test@example.com", "header.check@example.com"]


def load_env() -> dict[str, str]:
    env = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def http(method, url, body=None, headers=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            status, raw = res.status, res.read()
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read()
    try:
        parsed = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        parsed = raw.decode(errors="replace")
    return status, parsed, time.monotonic() - started


# ------------------------------------------------------------------ CRM readers


class Sheets:
    name = "Google Sheets"

    def __init__(self, env):
        self.base = "https://sheets.googleapis.com/v4/spreadsheets/" + env["SHEETS_SPREADSHEET_ID"]
        self.tab = env.get("SHEETS_TAB", "Leads")
        key_file = os.environ.get("GOOGLE_SA_KEY_FILE") or sys.exit("set GOOGLE_SA_KEY_FILE to the service-account key")
        cfg = ROOT / ".scratch" / "gcloud-sa"
        cfg.mkdir(parents=True, exist_ok=True)
        genv = dict(os.environ, CLOUDSDK_CONFIG=str(cfg))
        subprocess.run(["gcloud", "auth", "activate-service-account", f"--key-file={key_file}"], env=genv,
                       check=True, capture_output=True)
        self.token = subprocess.run(["gcloud", "auth", "print-access-token",
                                     "--scopes=https://www.googleapis.com/auth/spreadsheets"],
                                    env=genv, check=True, capture_output=True, text=True).stdout.strip()

    def _h(self):
        return {"Authorization": f"Bearer {self.token}"}

    def reset(self):
        rng = urllib.parse.quote(f"{self.tab}!A:Z")
        status, body, _ = http("POST", f"{self.base}/values/{rng}:clear", {}, self._h())
        assert status == 200, body

    def rows(self, render="UNFORMATTED_VALUE"):
        rng = urllib.parse.quote(f"{self.tab}!A1:L200")
        status, body, _ = http("GET", f"{self.base}/values/{rng}?valueRenderOption={render}", headers=self._h())
        assert status == 200, body
        return body.get("values", [])

    def records(self):
        values = self.rows()
        return [dict(zip(values[0], r)) for r in values[1:]] if values else []

    def set_cell(self, cell, value):
        rng = urllib.parse.quote(f"{self.tab}!{cell}")
        status, body, _ = http("PUT", f"{self.base}/values/{rng}?valueInputOption=RAW",
                               {"values": [[value]]}, self._h())
        assert status == 200, body

    def field(self, rec, key):
        return rec.get({"name": "Name", "company": "Company", "phone": "Phone", "email": "Email",
                        "intent": "Intent"}[key], "")


class HubSpot:
    name = "HubSpot"
    PROPS = ["raiin_lead_id", "raiin_intent", "raiin_budget_band", "raiin_urgency", "raiin_summary",
             "raiin_confidence", "raiin_needs_review"]

    def __init__(self, env):
        self.token = os.environ.get("HUBSPOT_TOKEN") or sys.exit("set HUBSPOT_TOKEN")
        self.mode = os.environ.get("HUBSPOT_PROPERTY_MODE", "custom")
        self.base = os.environ.get("HUBSPOT_API_BASE", "https://api.hubapi.com")  # override only for dry runs

    def _h(self):
        return {"Authorization": f"Bearer {self.token}"}

    def probe_mode(self) -> str:
        """custom if the raiin_* properties exist or can be created with this token, else standard."""
        status, _, _ = http("GET", f"{self.base}/crm/v3/properties/contacts/raiin_lead_id", headers=self._h())
        if status == 200:
            return "custom"
        status, body, _ = http("POST", f"{self.base}/crm/v3/properties/contacts", {
            "name": "raiin_lead_id", "label": "Intake Lead Id", "type": "string", "fieldType": "text",
            "groupName": "contactinformation"}, self._h())
        return "custom" if status in (200, 201) else "standard"

    def ensure_properties(self):
        if self.mode == "standard":
            return []
        created = []
        for prop in self.PROPS:
            status, _, _ = http("GET", f"{self.base}/crm/v3/properties/contacts/{prop}", headers=self._h())
            if status == 404:
                status, body, _ = http("POST", f"{self.base}/crm/v3/properties/contacts", {
                    "name": prop, "label": prop.replace("raiin_", "Intake ").replace("_", " ").title(),
                    "type": "string", "fieldType": "text", "groupName": "contactinformation"}, self._h())
                assert status in (200, 201), body
                created.append(prop)
        return created

    def find(self, email):
        status, body, _ = http("POST", f"{self.base}/crm/v3/objects/contacts/search", {
            "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ", "value": email}]}],
            "properties": ["email", "firstname", "lastname", "company", "phone", "raiin_intent", "raiin_lead_id",
                           "message"],
            "limit": 10}, self._h())
        assert status == 200, body
        return body["results"]

    def reset(self):
        # Only contacts this pipeline created: a synthetic @example.com email AND the raiin_lead_id tag.
        removed = 0
        for email in EMAILS:
            for c in self.find(email):
                tagged = c["properties"].get("raiin_lead_id") or (c["properties"].get("message") or "").startswith("[raiin] lead ")
                if tagged and email.endswith("@example.com"):
                    http("DELETE", f"{self.base}/crm/v3/objects/contacts/{c['id']}", headers=self._h())
                    removed += 1
        time.sleep(8 if removed else 0)  # the search index is eventually consistent
        return removed

    def records(self):
        time.sleep(8 if "hubapi" in self.base else 1)  # HubSpot search lags writes by a few seconds
        out = []
        for email in EMAILS:
            for c in self.find(email):
                out.append(c["properties"])
        return out

    def field(self, rec, key):
        return {"name": f"{rec.get('firstname') or ''} {rec.get('lastname') or ''}".strip(),
                "company": rec.get("company") or "", "phone": rec.get("phone") or "",
                "email": rec.get("email") or "",
                "intent": rec.get("raiin_intent") or self._intent_from_message(rec.get("message") or "")}[key]

    @staticmethod
    def _intent_from_message(message: str) -> str:
        for part in message.split("\n")[1:2]:
            for item in part.split(", "):
                if item.startswith("intent: "):
                    return item[len("intent: "):]
        return ""


# ------------------------------------------------------------------ scenarios


def lead(**kw):
    base = {"name": "Ana Silva", "email": EMAILS[0], "company": "Silva Physiotherapy",
            "phone": "+1 555 010 0142",
            "message": "We run two physiotherapy practices and want website enquiries classified and added to our "
                       "CRM automatically. Budget is about $9,000; we would like to start next month."}
    base.update(kw)
    return base


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--crm", choices=["sheets", "hubspot"], required=True)
    ap.add_argument("--probe-hubspot-mode", action="store_true", help="print custom|standard and exit")
    args = ap.parse_args()
    if args.probe_hubspot_mode:
        print(HubSpot({}).probe_mode())
        return 0
    env = load_env()
    key = env["INTAKE_API_KEY"]
    crm = Sheets(env) if args.crm == "sheets" else HubSpot(env)
    rows: list[tuple[str, str, str, bool]] = []

    def submit(payload, idem):
        return http("POST", f"{N8N}/webhook/leads", payload, {"X-API-Key": key, "Idempotency-Key": f"{RUN}-{idem}"})

    def check(scenario, expected, actual, ok):
        rows.append((scenario, expected, actual, bool(ok)))
        print(f"[{'PASS' if ok else 'FAIL'}] {scenario}: {actual}", flush=True)

    notes = []
    if args.crm == "hubspot":
        created = crm.ensure_properties()
        notes.append(f"`HUBSPOT_PROPERTY_MODE={crm.mode}`: " + (
            f"custom raiin_* contact properties (created by this run: {', '.join(created) or 'none, already present'})"
            if crm.mode == "custom" else "the token cannot create properties, so the extraction goes into the "
                                         "default `message` property, tagged `[raiin] lead <key>`"))
    removed = crm.reset()
    if args.crm == "hubspot":
        notes.append(f"demo contacts archived before the run (tagged by raiin_lead_id, @example.com): {removed}")

    s, b, t = submit(lead(), "normal")
    recs = crm.records()
    check("Normal lead, real model, real CRM", "200 accepted; exactly one record with the extracted intent",
          f"HTTP {s} {b.get('status')} in {t:.1f}s (model {b.get('llm', {}).get('model')}, "
          f"{b.get('llm', {}).get('calls')} call); {len(recs)} record(s), intent {crm.field(recs[0], 'intent') if recs else '-'}",
          s == 200 and len(recs) == 1 and crm.field(recs[0], "intent") == b["extraction"]["intent"])

    s2, b2, t2 = submit(lead(), "normal")
    recs = crm.records()
    check("Same request again (same Idempotency-Key)", "original response, no second write",
          f"HTTP {s2} in {t2:.2f}s, same body: {b2 == b}; {len(recs)} record(s)",
          s2 == 200 and b2 == b and len(recs) == 1)

    s3, b3, _ = submit(lead(message="Following up on my earlier request: we also need SMS reminders for "
                                    "appointments. Same budget."), "followup")
    recs = crm.records()
    expected_action = "exists" if args.crm == "sheets" else "updated"
    check("New message from the same email (new request)",
          f"no duplicate record; adapter reports `{expected_action}`",
          f"HTTP {s3}, crm action {b3.get('crm', {}).get('action')}; {len(recs)} record(s)",
          s3 == 200 and b3.get("crm", {}).get("action") == expected_action and len(recs) == 1)

    payload = lead(name='=HYPERLINK("http://evil.example","click")', email=EMAILS[1],
                   company="-2+3+cmd|' /C calc'!A0", phone="+1 555 010 0177")
    s4, b4, _ = submit(payload, "formula")
    recs = [r for r in crm.records() if crm.field(r, "email") == EMAILS[1]]
    rec = recs[0] if recs else {}
    name, company, phone = crm.field(rec, "name"), crm.field(rec, "company"), crm.field(rec, "phone")
    formulas = ""
    if args.crm == "sheets":
        formulas = [c for r in crm.rows("FORMULA") for c in r if isinstance(c, str) and c.startswith("=")]
    check("Formula injection in name and company", "stored as text with a leading apostrophe; phone kept as typed; "
          + ("no cell evaluates as a formula" if args.crm == "sheets" else "values stored verbatim"),
          f"HTTP {s4}; name {name[:24]!r}..., company {company[:14]!r}..., phone {phone!r}"
          + (f"; formula cells in the sheet: {len(formulas)}" if args.crm == "sheets" else ""),
          s4 == 200 and name.startswith("'=") and company.startswith("'-2") and phone == "+1 555 010 0177"
          and not formulas)

    if args.crm == "sheets":
        crm.set_cell("A1", "Lead ID")  # a person "renames" a column
        s5, b5, _ = submit(lead(name="Header Check", email=EMAILS[2], company="Check Ltd"), "header")
        count_after = len(crm.rows())
        _, dlq, _ = http("GET", f"{N8N}/webhook/ops/state?table=dlq", headers={"X-API-Key": key})
        open_entries = [d for d in dlq["rows"] if d["status"] == "open"]
        check("Header row changed by a person", "nothing appended; lead queued in the DLQ with the reason",
              f"HTTP {s5} {b5.get('status')}; rows unchanged ({count_after - 1}); DLQ: "
              f"{open_entries[-1]['reason'][:60] if open_entries else 'none'}...",
              s5 == 202 and count_after == 3 and open_entries and "header row" in open_entries[-1]["reason"])
        crm.set_cell("A1", "Lead Key")
        s6, b6, _ = http("POST", f"{N8N}/webhook/dlq/replay", {}, {"X-API-Key": key})
        recs = crm.records()
        check("Header restored, DLQ replayed", "the queued lead is written exactly once",
              f"replay HTTP {s6}, results {[r.get('status') for r in b6.get('results', [])]}; {len(recs)} records now",
              s6 == 200 and len(recs) == 3 and sum(crm.field(r, "email") == EMAILS[2] for r in recs) == 1)

    final = crm.records()
    passed = sum(r[3] for r in rows)
    write_report(args.crm, crm.name, rows, final, crm, notes)
    print(f"{passed}/{len(rows)} passed -> {OUT.relative_to(ROOT)}")
    return 0 if passed == len(rows) else 1


def write_report(target, crm_name, rows, final, crm, notes):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    section = [f"## {crm_name} (run {stamp})", "",
               f"Real model behind an OpenAI-compatible gateway, real {crm_name} API "
               f"(`CRM_TARGET={target}`). Results were read back from the {crm_name} API. Identifiers "
               "(spreadsheet ID, portal ID, contact IDs) and keys are not recorded.", ""]
    section += [f"- {n}" for n in notes] + ([""] if notes else [])
    section += ["| Scenario | Expected | Actual | Result |", "|---|---|---|---|"]
    section += [f"| {s} | {e} | {a.replace('|', '¦')} | {'PASS' if ok else 'FAIL'} |" for s, e, a, ok in rows]
    section += ["", f"Final contents read back from {crm_name} (synthetic data):", ""]
    if target == "sheets":
        values = crm.rows()
        if values:
            header = values[0]
            cols = [header.index(c) for c in ("Name", "Email", "Company", "Phone", "Intent", "Budget Band",
                                              "Urgency", "Confidence")]
            section += ["| " + " | ".join(header[c] for c in cols) + " |", "|" + "---|" * len(cols)]
            for r in values[1:]:
                section.append("| " + " | ".join(str(r[c]).replace("|", "¦") if c < len(r) else "" for c in cols) + " |")
    else:
        section += ["| Name | Email | Company | Phone | Intent |", "|---|---|---|---|---|"]
        for r in final:
            section.append("| " + " | ".join(crm.field(r, k).replace("|", "¦")
                                              for k in ("name", "email", "company", "phone", "intent")) + " |")
    section.append("")
    text = OUT.read_text() if OUT.exists() else ("# Real integrations\n\nRuns of `scripts/real_integrations.py` "
                                                  "against real services. Each section is replaced by the "
                                                  "latest run for that CRM.\n\n")
    marker = f"## {crm_name} (run "
    parts = text.split("\n## ")
    kept = [parts[0]] + ["## " + p for p in parts[1:] if not ("## " + p).startswith(marker)]
    OUT.write_text("\n".join(x.rstrip("\n") + "\n" for x in kept) + "\n" + "\n".join(section))


if __name__ == "__main__":
    sys.exit(main())
