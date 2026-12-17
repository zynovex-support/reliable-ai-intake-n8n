"""Shared helpers and fixtures for the acceptance suite.

The suite drives a running stack (``docker compose --profile test up``): it talks to the n8n
webhooks and to the mocks' control APIs only, exactly like an external client would.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

N8N = os.environ.get("RAIIN_N8N_URL", "http://127.0.0.1:5678")
LLM = os.environ.get("RAIIN_MOCK_LLM_URL", "http://127.0.0.1:19001")
SHEETS = os.environ.get("RAIIN_MOCK_SHEETS_URL", "http://127.0.0.1:19002")
HUBSPOT = os.environ.get("RAIIN_MOCK_HUBSPOT_URL", "http://127.0.0.1:19003")
TELEGRAM = os.environ.get("RAIIN_MOCK_TELEGRAM_URL", "http://127.0.0.1:19004")
MCP_URL = os.environ.get("RAIIN_MCP_URL", f"{N8N}/mcp/lead-tools")
MCP_TOKEN = os.environ.get("RAIIN_MCP_TOKEN", "test-mcp-token")
GUARD_MODEL = "mock-guard"
APPROVAL_CHANNEL = os.environ.get("APPROVAL_CHANNEL", "webhook")
API_KEY = os.environ.get("RAIIN_INTAKE_API_KEY", "test-intake-key")
CRM_TARGET = os.environ.get("CRM_TARGET", "sheets")
RAW_DIR = Path(__file__).resolve().parent.parent / "reports" / "raw"
PHASE = os.environ.get("RAIIN_PHASE", CRM_TARGET)


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: Any
    seconds: float


def request(method: str, url: str, body: Any = None, headers: dict[str, str] | None = None,
            timeout: float = 120) -> Response:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k.capitalize() if k.lower() == "user-agent" else k, v)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            status, raw, hdrs = res.status, res.read(), dict(res.headers)
    except urllib.error.HTTPError as err:
        status, raw, hdrs = err.code, err.read(), dict(err.headers)
    elapsed = time.monotonic() - started
    try:
        parsed = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        parsed = raw.decode(errors="replace")
    return Response(status, {k.lower(): v for k, v in hdrs.items()}, parsed, elapsed)


# ------------------------------------------------------------------ domain helpers


def lead(**overrides: Any) -> dict[str, Any]:
    """A synthetic lead. Every name, company, email and number here is made up."""
    base = {
        "name": "Dana Reyes",
        "email": "dana.reyes@example.com",
        "company": "Northwind Clinics",
        "phone": "+1 555 010 0199",
        "message": "We run three clinics and want our website form leads routed into our CRM automatically. "
                   "Budget is around 30k and we would like to start next month.",
        "source": "website-contact-form",
    }
    base.update(overrides)
    return base


def submit(payload: Any, idempotency_key: str | None = None, api_key: str | None = API_KEY) -> Response:
    headers = {}
    if api_key is not None:
        headers["X-API-Key"] = api_key
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return request("POST", f"{N8N}/webhook/leads", payload, headers)


def replay(body: dict[str, Any] | None = None) -> Response:
    return request("POST", f"{N8N}/webhook/dlq/replay", body or {}, {"X-API-Key": API_KEY})


def rows(table: str) -> list[dict[str, Any]]:
    res = request("GET", f"{N8N}/webhook/ops/state?table={table}", headers={"X-API-Key": API_KEY})
    assert res.status == 200, res.body
    return res.body["rows"]


def llm_script(queue: list[dict[str, Any]] | None = None, default: dict[str, Any] | None = None) -> None:
    request("POST", f"{LLM}/_control", {"queue": queue or [], "default": default})


def llm_calls(include_guard: bool = False) -> list[dict[str, Any]]:
    """Chat completion calls of the extraction models (the guardrail model is excluded by default)."""
    return [e for e in request("GET", f"{LLM}/_log").body if e["path"].endswith("/chat/completions")
            and (include_guard or (e.get("body") or {}).get("model") != GUARD_MODEL)]


def guard_calls() -> list[dict[str, Any]]:
    return [e for e in llm_calls(include_guard=True) if (e.get("body") or {}).get("model") == GUARD_MODEL]


def crm_script(queue: list[dict[str, Any]] | None = None, default: dict[str, Any] | None = None) -> None:
    url = SHEETS if CRM_TARGET == "sheets" else HUBSPOT
    request("POST", f"{url}/_control", {"queue": queue or [], "default": default})


def crm_records() -> list[dict[str, str]]:
    """Records in the active CRM mock, normalised to dicts with an 'email' key."""
    if CRM_TARGET == "sheets":
        tab = request("GET", f"{SHEETS}/_state").body["tabs"].get("Leads", [])
        if not tab:
            return []
        header = tab[0]
        return [dict(zip(header, r), email=r[header.index("Email")]) for r in tab[1:]]
    return [c["properties"] for c in request("GET", f"{HUBSPOT}/_state").body["contacts"]]


def crm_writes() -> list[dict[str, Any]]:
    """Write requests (append / create / update) received by the active CRM mock."""
    if CRM_TARGET == "sheets":
        log = request("GET", f"{SHEETS}/_log").body
        return [e for e in log if e["path"].endswith(":append") and "Lead Key" not in json.dumps(e["body"])]
    log = request("GET", f"{HUBSPOT}/_log").body
    return [e for e in log if e["method"] in ("PATCH",) or e["path"] == "/crm/v3/objects/contacts"]


def sink(name: str) -> list[dict[str, Any]]:
    """Bodies POSTed to a mock webhook sink (alerts, approvals, otlp)."""
    return [d["body"] for d in request("GET", f"{LLM}/_sink/{name}").body]


def alerts() -> list[dict[str, Any]]:
    return sink("alerts")


def wait_for(predicate, timeout: float = 20, interval: float = 0.5):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(interval)


# ------------------------------------------------------------------ fixtures


@pytest.fixture(scope="session", autouse=True)
def stack_ready():
    def healthy():
        try:
            return request("GET", f"{N8N}/healthz", timeout=3).status == 200 and \
                request("GET", f"{N8N}/webhook/ops/state?table=dlq", headers={"X-API-Key": API_KEY},
                        timeout=5).status == 200
        except OSError:
            return False

    if not wait_for(healthy, timeout=240, interval=2):
        pytest.exit("n8n stack is not reachable; start it with `docker compose --profile test up -d`", 2)


@pytest.fixture(autouse=True)
def clean_state():
    for url in (LLM, SHEETS, HUBSPOT, TELEGRAM):
        request("POST", f"{url}/_reset")
    res = request("POST", f"{N8N}/webhook/ops/reset", headers={"X-API-Key": API_KEY})
    assert res.status == 200, res.body
    yield


# ------------------------------------------------------------------ acceptance report


@dataclass
class Evidence:
    scenario: str = ""
    expected: str = ""
    actual: list[str] = field(default_factory=list)

    def note(self, text: str) -> None:
        self.actual.append(text)


_RESULTS: list[dict[str, Any]] = []


@pytest.fixture
def evidence(request) -> Evidence:
    doc = (request.function.__doc__ or "").strip().splitlines()
    ev = Evidence(scenario=doc[0] if doc else request.node.name)
    for line in doc[1:]:
        line = line.strip()
        if line.lower().startswith("expected:"):
            ev.expected = line.split(":", 1)[1].strip()
    request.node.evidence = ev
    return ev


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when == "call" or (rep.when == "setup" and rep.outcome != "passed"):
        ev = getattr(item, "evidence", None)
        _RESULTS.append({
            "test": item.name,
            "crm_target": CRM_TARGET,
            "phase": PHASE,
            "scenario": ev.scenario if ev else item.name,
            "expected": ev.expected if ev else "",
            "actual": "; ".join(ev.actual) if ev else "",
            "outcome": rep.outcome,
            "seconds": round(rep.duration, 1),
            "error": str(rep.longrepr).splitlines()[-1][:300] if rep.failed else "",
        })


def pytest_sessionfinish(session, exitstatus):
    if not _RESULTS:
        return
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    (RAW_DIR / f"results-{PHASE}.json").write_text(json.dumps(_RESULTS, indent=2))
