#!/usr/bin/env python3
"""Real-model smoke test: send 3 synthetic leads through the `real` profile and record a redacted transcript.

Prerequisites: `.env` filled in (real LLM endpoint), `make real-up`. The CRM may be real or the mock.
Writes reports/real-smoke.md. API keys and endpoint hostnames are never written to the report.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "real-smoke.md"
N8N = os.environ.get("RAIIN_N8N_URL", "http://127.0.0.1:5678")

# Synthetic leads only: people, companies, emails and numbers are made up.
LEADS = [
    {
        "name": "Priya Natarajan", "email": "priya.n@example.com", "company": "Brightline Dental Group",
        "phone": "+1 555 010 0142",
        "message": "We have 4 dental offices and our website form submissions sit in an inbox for days. "
                   "We want every request classified and pushed into HubSpot with the urgent ones flagged. "
                   "Budget is roughly $12k and we'd like it live before March. You can also text me at "
                   "555-010-0142.",
    },
    {
        "name": "Tom Becker", "email": "tom.becker@example.net", "company": "Becker Logistics",
        "message": "Our n8n workflow that sends contact forms to Claude and then to Google Sheets keeps breaking "
                   "when the AI step returns nothing. It is costing us leads every week. Can you fix it this "
                   "week? Happy to pay for a quick audit first.",
    },
    {
        "name": "Lena Okafor", "email": "lena@example.org", "company": "",
        "message": "Hi, I'm a freelance automation developer looking for subcontracting work on n8n and Make "
                   "projects. Portfolio available on request. My email is lena@example.org.",
    },
]
ENUMS = {
    "intent": {"new_project", "support", "partnership", "job_application", "spam", "other"},
    "budget_band": {"unknown", "under_5k", "5k_20k", "20k_50k", "over_50k"},
    "urgency": {"low", "medium", "high"},
}


def load_env() -> dict[str, str]:
    env = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def post(url: str, body: dict, key: str, idempotency_key: str) -> tuple[int, dict, float]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-API-Key": key,
                                          "Idempotency-Key": idempotency_key})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=120) as res:
            status, raw = res.status, res.read()
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read()
    return status, json.loads(raw or b"{}"), time.monotonic() - started


def check(extraction: dict) -> list[str]:
    problems = [f"{k}={extraction.get(k)!r}" for k, values in ENUMS.items() if extraction.get(k) not in values]
    if not isinstance(extraction.get("summary"), str) or not 0 < len(extraction["summary"]) <= 300:
        problems.append("summary length")
    if not isinstance(extraction.get("confidence"), (int, float)) or not 0 <= extraction["confidence"] <= 1:
        problems.append("confidence range")
    return problems


def main() -> int:
    env = load_env()
    key = os.environ.get("INTAKE_API_KEY") or env.get("INTAKE_API_KEY")
    if not key:
        print("INTAKE_API_KEY missing (.env)", file=sys.stderr)
        return 2
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    rows, ok = [], True
    for i, lead in enumerate(LEADS, 1):
        payload = dict(lead, source="real-smoke")
        status, body, seconds = post(f"{N8N}/webhook/leads", payload, key, f"smoke-{run_id}-{i}")
        extraction = body.get("extraction") or {}
        problems = check(extraction) if status == 200 else [f"HTTP {status}: {body}"]
        ok &= not problems and body.get("status") == "accepted"
        rows.append({"lead": i, "status": status, "seconds": round(seconds, 1), "body": body, "problems": problems})
        print(f"lead {i}: HTTP {status} in {seconds:.1f}s model_slot={body.get('model_slot')} "
              f"intent={extraction.get('intent')} problems={problems or 'none'}")

    req = urllib.request.Request(f"{N8N}/webhook/ops/state?table=leads", headers={"X-API-Key": key})
    with urllib.request.urlopen(req, timeout=30) as res:
        masked = {r["lead_key"]: json.loads(r["payload"])["masked_message"] for r in json.load(res)["rows"]}

    target = env.get("CRM_TARGET", "sheets")
    crm_base = env.get("SHEETS_BASE_URL" if target == "sheets" else "HUBSPOT_BASE_URL", "")
    crm_name = "Google Sheets" if target == "sheets" else "HubSpot"
    lines = [
        "# Real-model smoke test",
        "",
        f"Run `{run_id}` at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}: three synthetic leads sent "
        "through the `real` profile.",
        "",
        f"- LLM: OpenAI-compatible gateway, primary model `{env.get('LLM_PRIMARY_MODEL', '?')}`, fallback model "
        f"`{env.get('LLM_FALLBACK_MODEL', '?')}`, `LLM_RESPONSE_FORMAT={env.get('LLM_RESPONSE_FORMAT', 'json_schema')}`",
        f"- CRM: `{env.get('CRM_TARGET', 'sheets')}` adapter against "
        f"{'the mock server (no real CRM credentials in this run)' if 'mocks:' in crm_base else 'the real ' + crm_name + ' API'}",
        "- Keys and endpoint hostnames are not recorded. Leads are made up. Each request carries a fresh "
        "`Idempotency-Key`, so every lead makes a real model call even when the script is run again "
        "(the CRM adapter then reports `exists` for an email it already holds).",
        "",
        f"**Result: {'all 3 leads accepted and schema-valid' if ok else 'FAILED'}**",
        "",
        "| Lead | HTTP | Time | Model | Intent | Budget | Urgency | Confidence | Needs review | CRM action | Schema check |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        e = r["body"].get("extraction") or {}
        lines.append(f"| {r['lead']} | {r['status']} | {r['seconds']} s | {r['body'].get('model_slot', '-')} | "
                     f"{e.get('intent', '-')} | {e.get('budget_band', '-')} | {e.get('urgency', '-')} | "
                     f"{e.get('confidence', '-')} | {str(r['body'].get('needs_review', '-')).lower()} | "
                     f"{(r['body'].get('crm') or {}).get('action', '-')} | "
                     f"{'valid' if not r['problems'] else '; '.join(r['problems'])} |")
    lines += ["", "## Transcript", ""]
    for r, lead in zip(rows, LEADS):
        lines += [f"### Lead {r['lead']}", "", "Request body (synthetic):", "", "```json",
                  json.dumps(dict(lead, source="real-smoke"), indent=2), "```", "",
                  "Message text the model received (after PII masking):", "", "```text",
                  masked.get(r["body"].get("lead_key"), "(not found)"), "```", "",
                  f"Response (HTTP {r['status']}, {r['seconds']} s):", "", "```json",
                  json.dumps(r["body"], indent=2), "```", ""]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("\n".join(lines))
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
