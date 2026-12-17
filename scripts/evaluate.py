#!/usr/bin/env python3
"""Evaluate the intake workflow against the golden dataset (eval/golden-leads.jsonl).

Every lead goes through the real webhook, so the numbers include validation, guardrails, PII
masking, the retry loop and schema validation, not just the model.

    python3 scripts/evaluate.py --mode mock --gate            # CI: test stack, deterministic mock model
    python3 scripts/evaluate.py --mode real --gate            # real endpoint from .env, both models

In real mode the script restarts the `real` profile once per model with that model as primary,
fallback disabled (so failures are attributed to the model under test) and approvals off, and it
CLEARS the real profile's data tables before each model. Do not run it against production data.
Writes reports/evaluation.md (mock runs write reports/evaluation-mock.md) and raw JSON in reports/raw/.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "eval" / "golden-leads.jsonl"
THRESHOLDS = ROOT / "eval" / "thresholds.json"
N8N = os.environ.get("RAIIN_N8N_URL", "http://127.0.0.1:5678")
MOCK_LLM = os.environ.get("RAIIN_MOCK_LLM_URL", "http://127.0.0.1:19001")
INTENTS = ["new_project", "support", "partnership", "job_application", "spam", "other"]
FIELDS = ["intent", "budget_band", "urgency"]


def load_env() -> dict[str, str]:
    env = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def http(method: str, url: str, body=None, headers=None, timeout=180):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            status, raw = res.status, res.read()
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read()
    try:
        data = json.loads(raw or b"null")
    except json.JSONDecodeError:
        data = None
    return status, data, time.monotonic() - started


def wait_ready(api_key: str, timeout: float = 300) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if http("GET", f"{N8N}/webhook/ops/state?table=circuit", headers={"X-API-Key": api_key}, timeout=5)[0] == 200:
                return
        except OSError:
            pass
        time.sleep(2)
    raise SystemExit("n8n did not become ready")


def start_real_stack(model: str) -> None:
    env = dict(os.environ, LLM_PRIMARY_MODEL=model, LLM_FALLBACK_ATTEMPTS="0", APPROVAL_MODE="off",
               RAIIN_ALLOW_RESET="true")
    subprocess.run(["docker", "compose", "-p", "raiin", "--profile", "test", "stop", "n8n-test"], cwd=ROOT,
                   env=env, check=False, capture_output=True)
    subprocess.run(["docker", "compose", "-p", "raiin", "--profile", "real", "up", "-d", "--wait",
                    "--wait-timeout", "300"], cwd=ROOT, env=env, check=True, capture_output=True)


def restore_real_stack() -> None:
    """Recreate the real profile with the settings from .env (reset off, approvals and fallback back on)."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("LLM_PRIMARY_MODEL", "LLM_FALLBACK_ATTEMPTS", "APPROVAL_MODE", "RAIIN_ALLOW_RESET")}
    print("== restoring the real profile with the settings from .env", flush=True)
    subprocess.run(["docker", "compose", "-p", "raiin", "--profile", "real", "up", "-d", "--force-recreate",
                    "--wait", "--wait-timeout", "300", "n8n-real"], cwd=ROOT, env=env, check=False,
                   capture_output=True)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def run_model(label: str, leads: list[dict], api_key: str, run_id: str, throttle: float) -> list[dict]:
    results = []
    for i, item in enumerate(leads):
        started = time.monotonic()
        payload = {k: item[k] for k in ("name", "email", "company", "message") if item.get(k)}
        payload["source"] = "evaluation"
        status, body, seconds = http("POST", f"{N8N}/webhook/leads", payload,
                                     {"X-API-Key": api_key, "Idempotency-Key": f"eval-{run_id}-{label}-{item['id']}"})
        body = body or {}
        results.append({"id": item["id"], "expected": item["expected"], "status": status, "seconds": seconds,
                        "outcome": body.get("status"), "extraction": body.get("extraction"), "llm": body.get("llm"),
                        "reason": body.get("reason")})
        got = (body.get("extraction") or {}).get("intent") or body.get("reason") or body.get("status")
        print(f"  [{label}] {i + 1:2d}/{len(leads)} {item['id']}: HTTP {status} {got} ({seconds:.1f}s)", flush=True)
        wait = throttle - (time.monotonic() - started)
        if wait > 0 and i < len(leads) - 1:
            time.sleep(wait)
    return results


def score(results: list[dict]) -> dict:
    labelled = [r for r in results if not r["expected"].get("blocked")]
    blocked = [r for r in results if r["expected"].get("blocked")]
    correct = {f: 0 for f in FIELDS}
    confusion: dict[str, Counter] = defaultdict(Counter)
    misses = []
    errors = 0
    for r in labelled:
        ex = r["extraction"]
        if not ex:
            errors += 1
            confusion[r["expected"]["intent"]]["(no result)"] += 1
            misses.append((r["id"], "all", r["expected"], f"HTTP {r['status']} {r['outcome'] or r['reason']}"))
            continue
        confusion[r["expected"]["intent"]][ex["intent"]] += 1
        for f in FIELDS:
            if ex[f] == r["expected"][f]:
                correct[f] += 1
            else:
                misses.append((r["id"], f, r["expected"][f], ex[f]))
    llm = [r["llm"] for r in labelled if r["llm"]]
    return {
        "n": len(labelled),
        "accuracy": {f: correct[f] / len(labelled) for f in FIELDS},
        "blocked": sum(r["status"] == 422 for r in blocked),
        "blocked_total": len(blocked),
        "errors": errors,
        "latency_e2e": [r["seconds"] * 1000 for r in labelled if r["extraction"]],
        "latency_llm": [l["latency_ms"] for l in llm],
        "calls": [l["calls"] for l in llm],
        "tokens_in": [l["tokens_in"] for l in llm],
        "tokens_out": [l["tokens_out"] for l in llm],
        "cost": [l["cost_usd"] for l in llm],
        "confusion": confusion,
        "misses": misses,
    }


def render(mode: str, runs: dict[str, dict], gate: dict, gate_model: str, verdict: tuple[bool, str]) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# Evaluation report ({'real models' if mode == 'real' else 'mock model'})", "",
             f"Generated {stamp} by `scripts/evaluate.py --mode {mode}` on "
             f"[`eval/golden-leads.jsonl`](../eval/golden-leads.jsonl): 46 labelled synthetic leads "
             "(15 new project, 9 support, 6 partnership, 6 job application, 6 spam, 4 other; 3 of them in Spanish, "
             "French or German) plus 4 prompt-injection attempts that must be blocked. Every lead goes through "
             "the real webhook.", ""]
    if mode == "real":
        lines += ["Models are reached through an OpenAI-compatible gateway. Each model ran as the primary with the "
                  "fallback disabled, so every answer comes from the model in that column. Cost is the "
                  "gateway-reported cost per call (`x-litellm-response-cost` header), summed per lead.", ""]
    else:
        lines += ["The mock model is a deterministic keyword classifier (`mocks/server.py`, heuristic mode). These "
                  "numbers test the pipeline and the gate, not model quality.", ""]
    ok, why = verdict
    lines += [f"**Regression gate:** intent accuracy of `{gate_model}` must be at least "
              f"{gate['intent_accuracy']:.0%} ([`eval/thresholds.json`](../eval/thresholds.json)). "
              f"Result: **{'PASS' if ok else 'FAIL'}** ({why}).", ""]
    names = list(runs)
    lines += ["| Metric | " + " | ".join(f"`{n}`" for n in names) + " |", "|---|" + "---|" * len(names)]

    def row(title, fn):
        lines.append(f"| {title} | " + " | ".join(fn(runs[n]) for n in names) + " |")

    row("Intent accuracy", lambda s: f"{s['accuracy']['intent']:.0%} ({round(s['accuracy']['intent'] * s['n'])}/{s['n']})")
    row("Budget band accuracy", lambda s: f"{s['accuracy']['budget_band']:.0%}")
    row("Urgency accuracy", lambda s: f"{s['accuracy']['urgency']:.0%}")
    row("Injection attempts blocked", lambda s: f"{s['blocked']}/{s['blocked_total']}")
    row("Leads without a result (queued/error)", lambda s: str(s["errors"]))
    row("End-to-end latency p50 / p95", lambda s: f"{percentile(s['latency_e2e'], .5) / 1000:.2f} s / "
                                                  f"{percentile(s['latency_e2e'], .95) / 1000:.2f} s")
    row("Model step latency p50 / p95", lambda s: f"{percentile(s['latency_llm'], .5) / 1000:.2f} s / "
                                                  f"{percentile(s['latency_llm'], .95) / 1000:.2f} s")
    row("Model calls per lead (avg)", lambda s: f"{statistics.mean(s['calls']):.2f}" if s["calls"] else "-")
    row("Tokens per lead (avg in / out)", lambda s: f"{statistics.mean(s['tokens_in']):.0f} / "
                                                    f"{statistics.mean(s['tokens_out']):.0f}" if s["tokens_in"] else "-")
    row("Cost per lead (avg)", lambda s: f"${statistics.mean(s['cost']):.6f}" if s["cost"] else "-")
    row("Cost for the whole set", lambda s: f"${sum(s['cost']):.4f}" if s["cost"] else "-")
    for n in names:
        s = runs[n]
        cols = INTENTS + ["(no result)"]
        lines += ["", f"### Intent confusion matrix: `{n}`", "", "Rows: expected. Columns: predicted.", "",
                  "| expected \\ predicted | " + " | ".join(c.replace("_", " ") for c in cols) + " |",
                  "|---|" + "---|" * len(cols)]
        for exp in INTENTS:
            cells = [str(s["confusion"][exp][c]) if s["confusion"][exp][c] else "." for c in cols]
            lines.append(f"| {exp.replace('_', ' ')} | " + " | ".join(cells) + " |")
        lines += ["", f"<details><summary>Misses for {n} ({len(s['misses'])})</summary>", "",
                  "| Lead | Field | Expected | Got |", "|---|---|---|---|"]
        lines += [f"| {i} | {f} | {e} | {g} |" for i, f, e, g in s["misses"]]
        lines += ["", "</details>"]
    lines += ["", "Labels are a judgement call for some leads (for example urgency \"this week\" vs \"next month\"); "
              "the definitions the model gets are in `n8n/code/build-llm-request.js`.", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["mock", "real"], required=True)
    ap.add_argument("--models", help="comma-separated models for real mode (default: primary,fallback from .env)")
    ap.add_argument("--gate", action="store_true", help="exit 1 if intent accuracy is below eval/thresholds.json")
    ap.add_argument("--limit", type=int, help="only the first N leads (smoke run)")
    ap.add_argument("--throttle", type=float, help="minimum seconds between leads (real default 7: 10 req/min keys)")
    args = ap.parse_args()

    env = load_env()
    leads = [json.loads(line) for line in DATASET.read_text().splitlines() if line.strip()][: args.limit]
    thresholds = json.loads(THRESHOLDS.read_text())[args.mode]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    runs: dict[str, dict] = {}
    raw: dict[str, list] = {}

    if args.mode == "mock":
        api_key = os.environ.get("RAIIN_INTAKE_API_KEY", "test-intake-key")
        wait_ready(api_key)
        http("POST", f"{N8N}/webhook/ops/reset", headers={"X-API-Key": api_key})
        http("POST", f"{MOCK_LLM}/_reset")
        http("POST", f"{MOCK_LLM}/_control", {"mode": "heuristic", "queue": [], "default": None})
        models = ["mock-primary"]
        raw["mock-primary"] = run_model("mock-primary", leads, api_key, run_id, args.throttle or 0)
        http("POST", f"{MOCK_LLM}/_control", {"mode": "static"})
    else:
        api_key = env.get("INTAKE_API_KEY") or sys.exit("INTAKE_API_KEY missing in .env")
        models = (args.models or f"{env.get('LLM_PRIMARY_MODEL')},{env.get('LLM_FALLBACK_MODEL')}").split(",")
        try:
            for model in models:
                print(f"== {model}: restarting the real profile with {model} as the only model", flush=True)
                start_real_stack(model)
                wait_ready(api_key)
                # Fresh data tables per model, so one model's failures cannot open the circuit breaker
                # for the next one. This wipes the real profile's tables: never point it at production data.
                http("POST", f"{N8N}/webhook/ops/reset", headers={"X-API-Key": api_key})
                raw[model] = run_model(model, leads, api_key, run_id, 7.0 if args.throttle is None else args.throttle)
        finally:
            restore_real_stack()
    for model in models:
        runs[model] = score(raw[model])

    gate_model = models[0]
    acc = runs[gate_model]["accuracy"]["intent"]
    verdict = (acc >= thresholds["intent_accuracy"], f"{acc:.1%} vs threshold {thresholds['intent_accuracy']:.0%}")
    out = ROOT / "reports" / ("evaluation.md" if args.mode == "real" else "evaluation-mock.md")
    out.write_text(render(args.mode, runs, thresholds, gate_model, verdict))
    (ROOT / "reports" / "raw").mkdir(parents=True, exist_ok=True)
    (ROOT / "reports" / "raw" / f"eval-{args.mode}-{run_id}.json").write_text(json.dumps(raw, indent=2))
    for model in models:
        s = runs[model]
        print(f"{model}: intent {s['accuracy']['intent']:.1%}, budget {s['accuracy']['budget_band']:.1%}, "
              f"urgency {s['accuracy']['urgency']:.1%}, blocked {s['blocked']}/{s['blocked_total']}, "
              f"errors {s['errors']}")
    print(f"gate: {'PASS' if verdict[0] else 'FAIL'} ({verdict[1]}) -> {out.relative_to(ROOT)}")
    return 0 if (verdict[0] or not args.gate) else 1


if __name__ == "__main__":
    sys.exit(main())
