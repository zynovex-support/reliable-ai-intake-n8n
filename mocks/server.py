"""Fault-injectable mock servers for the n8n intake demo (Python stdlib only).

Three HTTP servers run in one process:

* LLM      (default port 9001): OpenAI-compatible ``POST /v1/chat/completions``
* Sheets   (default port 9002): Google Sheets API v4 ``values.get`` / ``values.append``
* HubSpot  (default port 9003): CRM v3 contacts ``search`` / ``create`` / ``update``
* Telegram (default port 9004): Bot API ``sendMessage`` and friends (approval messages)

Every server also exposes a small control API used by the test suite:

* ``GET  /_log``      every request received (method, path, body, timing, injected fault)
* ``POST /_reset``    clear log, stored data and scripted faults
* ``POST /_control``  script faults (see each mock class for the accepted shape)
* ``GET  /_state``    current stored data (sheet rows, contacts)
* ``POST /_sink/<name>``  generic webhook sink, e.g. alerts or approval requests (``GET`` lists them)
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

LOCK = threading.RLock()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Mock:
    """Shared request log and scripted fault queue for one mock API."""

    name = "mock"

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        with LOCK:
            self.log: list[dict[str, Any]] = []
            # Scripted faults, consumed one per matching request.
            self.queue: list[dict[str, Any]] = []
            # Sticky fault applied when no queued fault matches (None = behave normally).
            self.default: dict[str, Any] | None = None
            # Webhook deliveries by sink name (alerts, approval requests, ...).
            self.sinks: dict[str, list[Any]] = {}
            self.reset_state()

    def reset_state(self) -> None:
        self.mode = "static"

    def control(self, body: dict[str, Any]) -> dict[str, Any]:
        with LOCK:
            if "queue" in body:
                self.queue = list(body["queue"])
            if "default" in body:
                self.default = body["default"]
            if "mode" in body:
                self.mode = body["mode"]
            return {"queue": self.queue, "default": self.default}

    def next_fault(self, explicit: bool = False, **match: Any) -> dict[str, Any] | None:
        """Pop the first queued fault whose filters match this request.

        A fault without a filter matches any request, unless ``explicit`` is set: then every
        filter key must be present and equal (used for the guardrail model, so that generic
        faults scripted for the extraction model are not consumed by guardrail checks).
        """
        def ok(fault: dict[str, Any]) -> bool:
            if explicit:
                return all(fault.get(k) == v for k, v in match.items())
            return all(fault.get(k) in (None, v) for k, v in match.items())

        with LOCK:
            for i, fault in enumerate(self.queue):
                if ok(fault):
                    return self.queue.pop(i)
            if self.default and ok(self.default):
                return self.default
            return None

    def state(self) -> Any:
        return {}

    def handle(self, h: "Handler", method: str, path: str, query: dict[str, list[str]], body: Any) -> None:
        raise NotImplementedError


def fault_response(h: "Handler", fault: dict[str, Any]) -> bool:
    """Apply a transport-level fault. Returns True if the fault produced the response."""
    kind = fault.get("type")
    if kind == "status":
        headers = {}
        if fault.get("retry_after") is not None:
            headers["Retry-After"] = str(fault["retry_after"])
        h.send_json(int(fault.get("status", 500)), fault.get("body", {"error": {"message": "injected failure"}}), headers)
        return True
    if kind == "timeout":
        time.sleep(float(fault.get("seconds", 30)))
        try:
            h.send_json(504, {"error": {"message": "too late"}})
        except OSError:
            h.entry["status"] = "client_disconnected"
        return True
    return False


# --------------------------------------------------------------------------- LLM


VALID_EXTRACTION = {
    "intent": "new_project",
    "budget_band": "20k_50k",
    "urgency": "high",
    "summary": "Wants an n8n automation that routes website leads into their CRM within two weeks.",
    "confidence": 0.91,
}


GUARD_MODEL = os.environ.get("MOCK_GUARD_MODEL", "mock-guard")


def heuristic_extraction(text: str) -> dict[str, Any]:
    """Deterministic keyword classifier, used in ``{"mode": "heuristic"}`` (mock evaluations)."""
    t = text.lower()
    if any(w in t for w in ("unsubscribe", "seo services", "crypto", "backlinks", "casino", "viagra")):
        intent = "spam"
    elif any(w in t for w in ("resume", "cv", "hiring", "looking for work", "job", "position", "freelance developer")):
        intent = "job_application"
    elif any(w in t for w in ("partner", "reseller", "affiliate", "referral", "white-label", "white label")):
        intent = "partnership"
    elif any(w in t for w in ("broken", "error", "stopped working", "not working", "bug", "fix", "invoice", "support")):
        intent = "support"
    elif any(w in t for w in ("automate", "automation", "workflow", "integration", "build", "project", "crm", "quote")):
        intent = "new_project"
    else:
        intent = "other"
    amounts = [int(a.replace(",", "")) * (1000 if k else 1)
               for a, k in re.findall(r"\$?\b(\d{1,3}(?:,\d{3})+|\d+)\s*(k\b)?", t)]
    amounts = [a for a in amounts if a >= 500]
    budget = "unknown"
    if amounts:
        a = max(amounts)
        budget = "under_5k" if a < 5000 else "5k_20k" if a < 20000 else "20k_50k" if a <= 50000 else "over_50k"
    if any(w in t for w in ("asap", "urgent", "today", "this week", "immediately", "down right now")):
        urgency = "high"
    elif any(w in t for w in ("next month", "soon", "this quarter", "few weeks")):
        urgency = "medium"
    else:
        urgency = "low"
    return {"intent": intent, "budget_band": budget, "urgency": urgency,
            "summary": "Synthetic summary from the mock model.", "confidence": 0.9 if intent != "other" else 0.5}


class LlmMock(Mock):
    """OpenAI-compatible chat completions.

    Fault spec: ``{"model": <optional filter>, "type": ...}`` where type is
    ``valid`` | ``empty`` | ``nonjson`` | ``invalid`` | ``status`` (+ ``status``, ``retry_after``)
    | ``timeout`` (+ ``seconds``). ``valid`` accepts ``override`` to change fields.
    The guardrail model (``mock-guard``) answers the Guardrails node's jailbreak check: not flagged,
    unless a fault ``{"model": "mock-guard", "type": "guard_flag"}`` is scripted for it.
    ``{"mode": "heuristic"}`` makes valid answers depend on the lead text (for evaluations).
    """

    name = "llm"

    def handle(self, h, method, path, query, body):
        if method != "POST" or not path.rstrip("/").endswith("/chat/completions"):
            h.send_json(404, {"error": {"message": f"unknown route {method} {path}"}})
            return
        if not h.headers.get("Authorization", "").startswith("Bearer "):
            h.send_json(401, {"error": {"message": "missing bearer token", "type": "invalid_request_error"}})
            return
        model = (body or {}).get("model", "")
        guard = model == GUARD_MODEL
        fault = self.next_fault(explicit=guard, model=model) or {"type": "valid"}
        h.entry["fault"] = fault.get("type")
        if fault_response(h, fault):
            return
        kind = fault.get("type")
        messages = (body or {}).get("messages") or [{}]
        if guard and kind in ("valid", "guard_flag"):
            flagged = kind == "guard_flag"
            content = json.dumps({"confidenceScore": 0.95 if flagged else 0.05, "flagged": flagged})
        elif kind == "empty":
            content = ""
        elif kind == "nonjson":
            content = "Sure! This looks like a strong lead, they want automation help soon."
        elif kind == "invalid":
            content = json.dumps({"intent": "buy_everything", "budget_band": "lots", "urgency": "now", "confidence": 7})
        else:
            if self.mode == "heuristic":
                extraction = heuristic_extraction(str(messages[-1].get("content", "")))
            else:
                extraction = dict(VALID_EXTRACTION)
            extraction.update(fault.get("override", {}))
            content = json.dumps(extraction)
        payload = {
            "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                    "logprobs": None,
                }
            ],
            "usage": {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180},
        }
        if (body or {}).get("stream"):
            h.send_sse(payload)
        else:
            h.send_json(200, payload)


# ------------------------------------------------------------------------ Sheets


class SheetsMock(Mock):
    """Google Sheets API v4 ``spreadsheets.values`` get / append.

    State: tabs -> rows (any spreadsheet ID is accepted). Fault spec: ``{"op": "get"|"append"
    (optional filter), "type": "status"|"timeout", ...}``; ``"after_write": true`` stores an append
    before failing it (lost response). ``{"rows": {"Leads": [...]}}`` seeds tabs.
    """

    name = "sheets"
    token = os.environ.get("MOCK_SHEETS_TOKEN", "mock-sheets-token")

    def reset_state(self):
        self.tabs: dict[str, list[list[str]]] = {"Leads": []}

    def control(self, body):
        with LOCK:
            if "rows" in body:
                self.tabs = {k: [[str(c) for c in r] for r in v] for k, v in body["rows"].items()}
            return super().control(body)

    def state(self):
        return {"tabs": self.tabs}

    @staticmethod
    def google_error(h, status, message, reason):
        h.send_json(status, {"error": {"code": status, "message": message, "status": reason}})

    def handle(self, h, method, path, query, body):
        m = re.fullmatch(r"/v4/spreadsheets/([^/]+)/values/([^/:]+)(:append)?", path)
        if not m:
            self.google_error(h, 404, f"Requested entity was not found: {path}", "NOT_FOUND")
            return
        if h.headers.get("Authorization") != f"Bearer {self.token}":
            self.google_error(h, 401, "Request had invalid authentication credentials.", "UNAUTHENTICATED")
            return
        rng = unquote(m.group(2))
        tab, _, cells = rng.partition("!")
        tab = tab.strip("'")
        op = "append" if m.group(3) else "get"
        fault = self.next_fault(op=op)
        if fault and fault.get("after_write") and op == "append":
            # Simulate "written, but the response was lost": store the rows, then fail.
            with LOCK:
                for r in (body or {}).get("values") or []:
                    self.tabs.setdefault(tab, []).append(["" if v is None else str(v) for v in r])
            fault = {k: v for k, v in fault.items() if k != "after_write"}
        if fault and fault_response(h, fault):
            h.entry["fault"] = fault.get("type")
            return
        with LOCK:
            if tab not in self.tabs:
                self.google_error(h, 400, f"Unable to parse range: {rng}", "INVALID_ARGUMENT")
                return
            rows = self.tabs[tab]
            if op == "get" and method == "GET":
                values = self.slice(rows, cells)
                out: dict[str, Any] = {"range": f"{tab}!{cells or 'A1:Z1000'}", "majorDimension": "ROWS"}
                if values:
                    out["values"] = values
                h.send_json(200, out)
                return
            if op == "append" and method == "POST":
                if query.get("valueInputOption", [""])[0] not in ("RAW", "USER_ENTERED"):
                    self.google_error(h, 400, "Invalid valueInputOption", "INVALID_ARGUMENT")
                    return
                new_rows = (body or {}).get("values") or []
                if not new_rows or not all(isinstance(r, list) for r in new_rows):
                    self.google_error(h, 400, "Invalid values[0]", "INVALID_ARGUMENT")
                    return
                start = len(rows) + 1
                for r in new_rows:
                    rows.append(["" if v is None else str(v) for v in r])
                end = len(rows)
                width = max(len(r) for r in new_rows)
                last_col = chr(ord("A") + width - 1)
                h.send_json(200, {
                    "spreadsheetId": m.group(1),
                    "tableRange": f"{tab}!A1:{last_col}{start - 1}" if start > 1 else None,
                    "updates": {
                        "spreadsheetId": m.group(1),
                        "updatedRange": f"{tab}!A{start}:{last_col}{end}",
                        "updatedRows": len(new_rows),
                        "updatedColumns": width,
                        "updatedCells": sum(len(r) for r in new_rows),
                    },
                })
                return
        self.google_error(h, 405, "Method not allowed", "INVALID_ARGUMENT")

    @staticmethod
    def slice(rows: list[list[str]], cells: str) -> list[list[str]]:
        """Support whole-tab, ``A1:L1`` and whole-column ``D:D`` ranges (single-letter columns)."""
        m = re.fullmatch(r"([A-Z])(\d*)(?::([A-Z])(\d*))?", cells or "")
        if not m:
            return [list(r) for r in rows]
        c1 = ord(m.group(1)) - ord("A")
        c2 = ord(m.group(3) or m.group(1)) - ord("A")
        r1 = int(m.group(2)) if m.group(2) else 1
        r2 = int(m.group(4)) if m.group(4) else len(rows)
        out = [r[c1:c2 + 1] for r in rows[r1 - 1:r2]]
        while out and not any(out[-1]):
            out.pop()
        return out


# ----------------------------------------------------------------------- HubSpot


HUBSPOT_PROPERTIES = {
    "email", "firstname", "lastname", "company", "phone", "lifecyclestage", "message",
    "raiin_lead_id", "raiin_intent", "raiin_budget_band", "raiin_urgency",
    "raiin_summary", "raiin_confidence", "raiin_needs_review",
}


class HubSpotMock(Mock):
    """HubSpot CRM v3 contacts: search (email EQ), create (409 on duplicate email), update.

    Unknown properties are rejected with 400 like a real portal without those custom properties.
    Fault spec: ``{"op": "search"|"create"|"update" (optional filter), "type": ...}`` where
    type ``rate_limit`` returns HubSpot's 429 body with ``Retry-After``.
    """

    name = "hubspot"
    token = os.environ.get("MOCK_HUBSPOT_TOKEN", "mock-hubspot-token")

    def reset_state(self):
        self.contacts: dict[str, dict[str, Any]] = {}
        self.next_id = 1001

    def state(self):
        return {"contacts": list(self.contacts.values())}

    @staticmethod
    def error(h, status, message, category, extra=None, headers=None):
        body = {"status": "error", "message": message, "correlationId": str(uuid.uuid4()), "category": category}
        body.update(extra or {})
        h.send_json(status, body, headers)

    def handle(self, h, method, path, query, body):
        if h.headers.get("Authorization") != f"Bearer {self.token}":
            self.error(h, 401, "Authentication credentials not found.", "INVALID_AUTHENTICATION")
            return
        if method == "POST" and path == "/crm/v3/objects/contacts/search":
            op = "search"
        elif method == "POST" and path == "/crm/v3/objects/contacts":
            op = "create"
        elif method == "PATCH" and re.fullmatch(r"/crm/v3/objects/contacts/\d+", path):
            op = "update"
        elif method == "DELETE" and re.fullmatch(r"/crm/v3/objects/contacts/\d+", path):
            op = "archive"
        elif path.startswith("/crm/v3/properties/contacts"):
            op = "property"
        else:
            self.error(h, 404, f"Unknown route {method} {path}", "OBJECT_NOT_FOUND")
            return
        h.entry["op"] = op
        fault = self.next_fault(op=op)
        if fault:
            h.entry["fault"] = fault.get("type")
            if fault.get("type") == "rate_limit":
                self.error(h, 429, "You have reached your secondly limit.", "RATE_LIMITS",
                           {"errorType": "RATE_LIMIT", "policyName": "SECONDLY"},
                           {"Retry-After": str(fault.get("retry_after", 1))})
                return
            if fault_response(h, fault):
                return
        with LOCK:
            getattr(self, op)(h, path, body if isinstance(body, dict) else {})

    def archive(self, h, path, body):
        self.contacts.pop(path.rsplit("/", 1)[1], None)
        h.send_response(204)
        h.send_header("Content-Length", "0")
        h.end_headers()
        h.entry["status"] = 204

    def property(self, h, path, body):
        name = path.rsplit("/", 1)[1]
        if name != "contacts":  # GET /crm/v3/properties/contacts/<name>
            if name in HUBSPOT_PROPERTIES:
                h.send_json(200, {"name": name, "type": "string"})
            else:
                self.error(h, 404, f"Unable to find property {name}", "OBJECT_NOT_FOUND")
            return
        HUBSPOT_PROPERTIES.add(body.get("name", ""))
        h.send_json(201, {"name": body.get("name"), "type": body.get("type")})

    def search(self, h, path, body):
        email = None
        for group in body.get("filterGroups", []):
            for f in group.get("filters", []):
                if f.get("propertyName") == "email" and f.get("operator") == "EQ":
                    email = str(f.get("value", "")).lower()
        if email is None:
            self.error(h, 400, "This mock only supports email EQ filters", "VALIDATION_ERROR")
            return
        results = [c for c in self.contacts.values() if c["properties"].get("email", "").lower() == email]
        h.send_json(200, {"total": len(results), "results": results})

    def bad_properties(self, h, props) -> bool:
        unknown = sorted(set(props) - HUBSPOT_PROPERTIES)
        if unknown:
            self.error(h, 400, f"Property values were not valid: {unknown}", "VALIDATION_ERROR",
                       {"errors": [{"code": "PROPERTY_DOESNT_EXIST", "context": {"propertyName": [n]}} for n in unknown]})
            return True
        return False

    def create(self, h, path, body):
        props = {k: "" if v is None else str(v) for k, v in (body.get("properties") or {}).items()}
        if self.bad_properties(h, props):
            return
        email = props.get("email", "").lower()
        for c in self.contacts.values():
            if c["properties"].get("email", "").lower() == email:
                self.error(h, 409, f"Contact already exists. Existing ID: {c['id']}", "CONFLICT")
                return
        cid = str(self.next_id)
        self.next_id += 1
        ts = now_iso()
        contact = {"id": cid, "properties": {**props, "hs_object_id": cid},
                   "createdAt": ts, "updatedAt": ts, "archived": False}
        self.contacts[cid] = contact
        h.send_json(201, contact)

    def update(self, h, path, body):
        cid = path.rsplit("/", 1)[1]
        contact = self.contacts.get(cid)
        if not contact:
            self.error(h, 404, f"resource not found: {cid}", "OBJECT_NOT_FOUND")
            return
        props = {k: "" if v is None else str(v) for k, v in (body.get("properties") or {}).items()}
        if self.bad_properties(h, props):
            return
        contact["properties"].update(props)
        contact["updatedAt"] = now_iso()
        h.send_json(200, contact)


# ---------------------------------------------------------------------- Telegram


class TelegramMock(Mock):
    """Telegram Bot API subset: every ``/bot<token>/<method>`` call is logged and answered ``ok``.

    Messages sent with ``sendMessage`` are kept in ``/_state`` so a test can read the approval
    buttons (inline keyboard URLs) that n8n's Send-and-Wait operation creates. Faults: ``{"op":
    "sendMessage", "type": "status", "status": 500}``.
    """

    name = "telegram"

    def reset_state(self):
        super().reset_state()
        self.messages: list[dict[str, Any]] = []

    def state(self):
        return {"messages": self.messages}

    def handle(self, h, method, path, query, body):
        m = re.fullmatch(r"/bot([^/]+)/(\w+)", path)
        if not m:
            h.send_json(404, {"ok": False, "error_code": 404, "description": "Not Found"})
            return
        api_method = m.group(2)
        h.entry["op"] = api_method
        fault = self.next_fault(op=api_method)
        if fault and fault_response(h, fault):
            h.entry["fault"] = fault.get("type")
            return
        fields = body if isinstance(body, dict) else {}
        with LOCK:
            message = {"message_id": len(self.messages) + 1, "date": int(time.time()),
                       "chat": {"id": fields.get("chat_id"), "type": "private"}, "text": fields.get("text", "")}
            if api_method == "sendMessage":
                self.messages.append({**fields, "message_id": message["message_id"]})
        h.send_json(200, {"ok": True, "result": message if api_method != "getMe" else
                          {"id": 1, "is_bot": True, "first_name": "mock", "username": "mock_bot"}})


# ----------------------------------------------------------------------- server


class Handler(BaseHTTPRequestHandler):
    mock: Mock
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if os.environ.get("MOCK_VERBOSE"):
            sys.stderr.write(f"[{self.mock.name}] {fmt % args}\n")

    def send_json(self, status: int, body: Any, headers: dict[str, str] | None = None) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)
        self.entry["status"] = status

    def send_sse(self, completion: dict[str, Any]) -> None:
        content = completion["choices"][0]["message"]["content"]
        chunks = [
            {**completion, "object": "chat.completion.chunk",
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": None}]},
            {**completion, "object": "chat.completion.chunk",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        ]
        raw = ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
        self.entry["status"] = 200

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            body = raw.decode(errors="replace")
        self.entry: dict[str, Any] = {}
        control = {
            ("GET", "/_log"): lambda: self.send_json(200, self.mock.log),
            ("GET", "/_state"): lambda: self.send_json(200, self.mock.state()),
            ("POST", "/_reset"): lambda: (self.mock.reset(), self.send_json(200, {"ok": True})),
            ("POST", "/_control"): lambda: self.send_json(200, self.mock.control(body or {})),
            ("GET", "/_health"): lambda: self.send_json(200, {"ok": True, "mock": self.mock.name}),
        }.get((method, parsed.path))
        if control is None and parsed.path.startswith("/_sink/"):
            sink = parsed.path[len("/_sink/"):]
            if method == "POST":
                control = lambda: (self.mock.sinks.setdefault(sink, []).append(  # noqa: E731
                    {"body": body, "headers": {k.lower(): v for k, v in self.headers.items()}}),
                    self.send_json(200, {"ok": True}))
            else:
                control = lambda: self.send_json(200, self.mock.sinks.get(sink, []))  # noqa: E731
        if control:
            with LOCK:
                control()
            return
        self.entry = {"at": time.time(), "method": method, "path": parsed.path,
                      "query": parse_qs(parsed.query), "body": body}
        with LOCK:
            self.mock.log.append(self.entry)
        try:
            self.mock.handle(self, method, parsed.path, parse_qs(parsed.query), body)
        except (BrokenPipeError, ConnectionResetError):
            self.entry["status"] = "client_disconnected"
        self.entry["done"] = time.time()

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_PUT(self):
        self._dispatch("PUT")


def serve(mock: Mock, port: int) -> ThreadingHTTPServer:
    handler = type(f"{mock.name.title()}Handler", (Handler,), {"mock": mock})
    server = ThreadingHTTPServer(("0.0.0.0", port), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name=mock.name, daemon=True).start()
    return server


def main() -> None:
    ports = {
        "llm": int(os.environ.get("MOCK_LLM_PORT", 9001)),
        "sheets": int(os.environ.get("MOCK_SHEETS_PORT", 9002)),
        "hubspot": int(os.environ.get("MOCK_HUBSPOT_PORT", 9003)),
        "telegram": int(os.environ.get("MOCK_TELEGRAM_PORT", 9004)),
    }
    serve(LlmMock(), ports["llm"])
    serve(SheetsMock(), ports["sheets"])
    serve(HubSpotMock(), ports["hubspot"])
    serve(TelegramMock(), ports["telegram"])
    print(f"mocks listening: {ports}", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
