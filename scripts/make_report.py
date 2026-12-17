#!/usr/bin/env python3
"""Build reports/acceptance.md from the raw pytest results of both CRM phases."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "reports" / "raw"
OUT = ROOT / "reports" / "acceptance.md"
ICON = {"passed": "PASS", "failed": "FAIL", "skipped": "skip"}


def cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def main() -> int:
    results = []
    for phase in ("sheets", "hubspot", "telegram"):
        path = RAW / f"results-{phase}.json"
        if path.exists():
            results += [r for r in json.loads(path.read_text()) if r["outcome"] != "skipped"]
    if not results:
        print("no raw results found", file=sys.stderr)
        return 1
    compose = (ROOT / "docker-compose.yml").read_text()
    n8n_version = re.search(r"image: n8nio/n8n:(\S+)", compose).group(1)
    passed = sum(r["outcome"] == "passed" for r in results)
    failed = len(results) - passed
    total_s = sum(r["seconds"] for r in results)
    lines = [
        "# Acceptance report",
        "",
        f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} by `make test` against "
        f"n8n `{n8n_version}` and the fault-injection mocks.",
        "",
        f"**{passed} passed, {failed} failed** ({len(results)} checks, {total_s:.0f} s of test time). "
        "Three phases: everything with `CRM_TARGET=sheets`; the CRM tests again with `CRM_TARGET=hubspot`; the "
        "Telegram approval tests with `APPROVAL_CHANNEL=telegram` (see the Phase column).",
        "",
        "| # | Scenario | Expected | Actual | Phase | Result | Time |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(results, 1):
        actual = r["actual"] or ""
        if r["outcome"] == "failed":
            actual = f"{actual} **{r['error']}**".strip()
        lines.append(f"| {i} | {cell(r['scenario'])} | {cell(r['expected'])} | {cell(actual)} | "
                     f"{r.get('phase', r['crm_target'])} | {ICON[r['outcome']]} | {r['seconds']} s |")
    lines += ["", "Raw results: `reports/raw/` (not committed). Source: `tests/test_acceptance.py`.", ""]
    OUT.write_text("\n".join(lines))
    print(f"{passed} passed, {failed} failed -> {OUT.relative_to(ROOT)}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
