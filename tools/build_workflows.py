#!/usr/bin/env python3
"""Generate the n8n workflow JSON files in n8n/workflows/ from readable Python definitions.

The generated JSON is committed so it can be imported into any n8n instance directly.
Code node bodies live in n8n/code/*.js and are inlined here.

    python3 tools/build_workflows.py          # write files
    python3 tools/build_workflows.py --check  # fail if committed files are stale
"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "n8n" / "workflows"
CODE = ROOT / "n8n" / "code"

# Stable IDs so workflows can reference each other and credentials survive re-imports.
WF = {
    "intake": "raiinIntake00001",
    "process": "raiinProcess0001",
    "sheets": "raiinCrmSheets01",
    "hubspot": "raiinCrmHubspot1",
    "alert": "raiinAlert000001",
    "errors": "raiinErrorHandl1",
    "replay": "raiinDlqReplay01",
    "ops": "raiinOps00000001",
}
CRED = {
    "intake": ("httpHeaderAuth", "raiinIntakeKey01", "Intake API key"),
    "llm_primary": ("httpBearerAuth", "raiinLlmPrimary1", "LLM primary API key"),
    "llm_fallback": ("httpBearerAuth", "raiinLlmFallbck1", "LLM fallback API key"),
    "sheets": ("httpBearerAuth", "raiinSheetsTok01", "Google Sheets access token"),
    "hubspot": ("httpBearerAuth", "raiinHubspotTok1", "HubSpot private app token"),
}
TABLES: dict[str, dict[str, str]] = {
    "raiin_leads": {
        "lead_key": "string", "fingerprint": "string", "status": "string", "payload": "string",
        "result": "string", "response": "string", "response_code": "number", "crm_record_id": "string",
        "attempts": "number", "last_error": "string",
    },
    "raiin_dlq": {
        "lead_key": "string", "stage": "string", "reason": "string", "attempts": "number",
        "status": "string", "resolved_at": "string",
    },
    "raiin_circuit": {"name": "string", "failures": "number", "opened_at": "number"},
    "raiin_events": {"kind": "string", "lead_key": "string", "reason": "string", "detail": "string"},
}
SHEET_HEADER = [
    "Lead Key", "Received At", "Name", "Email", "Company", "Phone",
    "Intent", "Budget Band", "Urgency", "Summary", "Confidence", "Needs Review",
]
INJECTION_PATTERNS = [
    ("override_instructions",
     r"/\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(instructions?|prompts?|rules|guidelines|guardrails)\b/i"),
    ("system_prompt_probe", r"/\b(system|developer|hidden)\s+(prompt|message|instructions?)\b/i"),
    ("role_hijack", r"/\byou\s+are\s+now\b|\bact\s+as\s+(an?\s+)?(unfiltered|jailbroken|different)\b/i"),
    ("fake_chat_markup", r"/<\|?\/?(system|assistant|im_start|im_end)\|?>|\[\/?INST\]/i"),
    ("jailbreak_terms", r"/\b(jailbreak|DAN\s+mode|do\s+anything\s+now|developer\s+mode)\b/i"),
]
PII_ENTITIES = ["EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD", "IBAN_CODE", "US_SSN", "IP_ADDRESS", "CRYPTO"]


def uid(*parts: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "raiin/" + "/".join(parts)))


def code(name: str) -> str:
    return (CODE / name).read_text()


class Workflow:
    def __init__(self, key: str, name: str, error_workflow: bool = True) -> None:
        self.key = key
        self.data: dict = {
            "id": WF[key],
            "name": name,
            "nodes": [],
            "connections": {},
            "settings": {
                "executionOrder": "v1",
                "callerPolicy": "workflowsFromSameOwner",
                "saveDataErrorExecution": "all",
                "saveDataSuccessExecution": "all",
                "saveManualExecutions": True,
            },
            "active": False,
            "pinData": {},
            "meta": {"templateCredsSetupCompleted": True},
            "tags": [],
        }
        if error_workflow:
            self.data["settings"]["errorWorkflow"] = WF["errors"]

    def add(self, name: str, type_: str, version: float, params: dict, pos: tuple[int, int], **extra) -> str:
        node = {
            "id": uid(self.key, name),
            "name": name,
            "type": type_,
            "typeVersion": version,
            "position": [pos[0] * 240, pos[1] * 180],
            "parameters": params,
        }
        cred = extra.pop("cred", None)
        if cred:
            ctype, cid, cname = CRED[cred]
            node["credentials"] = {ctype: {"id": cid, "name": cname}}
        if extra.pop("webhook", False):
            node["webhookId"] = uid(self.key, name, "webhook")
        node.update(extra)
        self.data["nodes"].append(node)
        return name

    def link(self, src: str, dst: str, out: int = 0, kind: str = "main") -> None:
        outputs = self.data["connections"].setdefault(src, {}).setdefault(kind, [])
        while len(outputs) <= out:
            outputs.append([])
        outputs[out].append({"node": dst, "type": kind, "index": 0})

    def chain(self, *names: str) -> None:
        for a, b in zip(names, names[1:]):
            self.link(a, b)

    def write(self) -> Path:
        path = OUT / f"{self.key}.json"
        path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n")
        return path


# ----------------------------------------------------------------------------- node helpers


def is_true(expression: str, cid: str) -> dict:
    return {
        "id": uid("cond", cid),
        "leftValue": "={{ " + expression + " }}",
        "rightValue": "",
        "operator": {"type": "boolean", "operation": "true", "singleValue": True},
    }


def conditions(expression: str, cid: str) -> dict:
    return {
        "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
        "conditions": [is_true(expression, cid)],
        "combinator": "and",
    }


def if_node(wf: Workflow, name: str, expression: str, pos) -> str:
    return wf.add(name, "n8n-nodes-base.if", 2.2,
                  {"conditions": conditions(expression, wf.key + name), "looseTypeValidation": True, "options": {}}, pos)


def switch_node(wf: Workflow, name: str, rules: list[tuple[str, str]], pos, fallback: str | None = None) -> str:
    params: dict = {
        "rules": {
            "values": [
                {"conditions": conditions(expr, f"{wf.key}{name}{key}"), "renameOutput": True, "outputKey": key}
                for key, expr in rules
            ]
        },
        "looseTypeValidation": True,
        "options": {},
    }
    if fallback:
        params["options"] = {"fallbackOutput": "extra", "renameFallbackOutput": fallback}
    return wf.add(name, "n8n-nodes-base.switch", 3.2, params, pos)


def set_node(wf: Workflow, name: str, fields: dict[str, tuple[str, str]], pos, **extra) -> str:
    assignments = [
        {"id": uid(wf.key, name, k), "name": k, "value": v, "type": t} for k, (t, v) in fields.items()
    ]
    return wf.add(name, "n8n-nodes-base.set", 3.4, {"assignments": {"assignments": assignments}, "options": {}},
                  pos, **extra)


def code_node(wf: Workflow, name: str, filename: str, pos) -> str:
    return wf.add(name, "n8n-nodes-base.code", 2, {"jsCode": code(filename)}, pos)


def noop(wf: Workflow, name: str, pos) -> str:
    return wf.add(name, "n8n-nodes-base.noOp", 1, {}, pos)


def table(name: str) -> dict:
    return {"__rl": True, "mode": "name", "value": name, "cachedResultName": name}


def columns(table_name: str, values: dict[str, str], matching: list[str] | None = None) -> dict:
    schema = [
        {
            "id": col, "displayName": col, "required": False, "defaultMatch": False, "display": True,
            "type": typ, "readOnly": False, "removed": col not in values,
        }
        for col, typ in TABLES[table_name].items()
    ]
    return {
        "mappingMode": "defineBelow", "value": values, "matchingColumns": matching or [], "schema": schema,
        "attemptToConvertTypes": False, "convertFieldsToString": False,
    }


def filters(*conds: tuple[str, str, str]) -> dict:
    return {"conditions": [{"keyName": k, "condition": c, "keyValue": v} for k, c, v in conds]}


def dt_insert(wf, name, tbl, values, pos, **extra):
    return wf.add(name, "n8n-nodes-base.dataTable", 1.1, {
        "resource": "row", "operation": "insert", "dataTableId": table(tbl), "columns": columns(tbl, values),
        "options": {},
    }, pos, **extra)


def dt_get(wf, name, tbl, conds, pos, limit: int | str = 1, all_conditions=True, **extra):
    params = {
        "resource": "row", "operation": "get", "dataTableId": table(tbl),
        "matchType": "allConditions" if all_conditions else "anyCondition",
        "filters": filters(*conds), "limit": limit, "orderBy": True, "orderByColumn": "id",
        "orderByDirection": "ASC",
    }
    if limit == "all":
        params.pop("limit")
        params["returnAll"] = True
    return wf.add(name, "n8n-nodes-base.dataTable", 1.1, params, pos, **extra)


def dt_update(wf, name, tbl, conds, values, pos, op="update", **extra):
    return wf.add(name, "n8n-nodes-base.dataTable", 1.1, {
        "resource": "row", "operation": op, "dataTableId": table(tbl), "matchType": "allConditions",
        "filters": filters(*conds), "columns": columns(tbl, values), "options": {},
    }, pos, **extra)


def webhook(wf, name, method, path, pos):
    return wf.add(name, "n8n-nodes-base.webhook", 2.1, {
        "httpMethod": method, "path": path, "authentication": "headerAuth", "responseMode": "responseNode",
        "options": {},
    }, pos, cred="intake", webhook=True)


def respond(wf, name, code_expr: int | str, body_expr: str, pos, headers: dict[str, str] | None = None):
    options: dict = {"responseCode": code_expr}
    if headers:
        options["responseHeaders"] = {"entries": [{"name": k, "value": v} for k, v in headers.items()]}
    return wf.add(name, "n8n-nodes-base.respondToWebhook", 1.4,
                  {"respondWith": "json", "responseBody": body_expr, "options": options}, pos)


def http(wf, name, method, url, pos, cred=None, body=None, full=False, timeout=None, **extra):
    params: dict = {"method": method, "url": url, "options": {}}
    if cred:
        params.update({"authentication": "genericCredentialType", "genericAuthType": "httpBearerAuth"})
    if body is not None:
        params.update({"sendBody": True, "specifyBody": "json", "jsonBody": body})
    if full:
        params["options"]["response"] = {"response": {"fullResponse": True, "neverError": True}}
    if timeout:
        params["options"]["timeout"] = timeout
    return wf.add(name, "n8n-nodes-base.httpRequest", 4.2, params, pos, cred=cred, **extra)


def execute(wf, name, target: str, pos, mode="once", **extra):
    return wf.add(name, "n8n-nodes-base.executeWorkflow", 1.2, {
        "workflowId": {"__rl": True, "mode": "id", "value": WF[target]},
        "workflowInputs": {"mappingMode": "defineBelow", "value": {}, "matchingColumns": [], "schema": [],
                           "attemptToConvertTypes": False, "convertFieldsToString": True},
        "mode": mode, "options": {"waitForSubWorkflow": True},
    }, pos, **extra)


def trigger(wf, name, pos):
    return wf.add(name, "n8n-nodes-base.executeWorkflowTrigger", 1.1, {"inputSource": "passthrough"}, pos)


def sticky(wf, name, text, pos, width=420, height=200):
    return wf.add(name, "n8n-nodes-base.stickyNote", 1, {"content": text, "width": width, "height": height}, pos)


RETRY = {"retryOnFail": True, "maxTries": 3, "waitBetweenTries": 2000}
NOW = "={{ $now.toISO() }}"


# ----------------------------------------------------------------------------- workflows


def intake() -> Workflow:
    wf = Workflow("intake", "Lead intake (webhook)")
    V = "$('Validate input').first().json"
    sticky(wf, "About", "## Guarded lead intake\nHeader-authenticated webhook -> validation -> prompt-injection "
           "check -> PII masking -> idempotency claim -> processing sub-workflow.\nEvery path answers with JSON; "
           "accepted leads are never dropped (see the DLQ in *Process lead*).", (0, -2), width=520, height=160)
    webhook(wf, "Lead webhook", "POST", "leads", (0, 0))
    code_node(wf, "Validate input", "validate-input.js", (1, 0))
    if_node(wf, "Input valid?", "$json.valid", (2, 0))
    dt_insert(wf, "Log validation reject", "raiin_events", {
        "kind": "rejected", "lead_key": "", "reason": "validation_failed",
        "detail": "={{ JSON.stringify($json.errors) }}",
    }, (3, 2))
    respond(wf, "Respond 400", 400,
            "={{ { status: 'rejected', reason: 'validation_failed', errors: " + V + ".errors } }}", (4, 2))
    wf.add("Detect prompt injection", "@n8n/n8n-nodes-langchain.guardrails", 2, {
        "operation": "classify",
        "text": "={{ $json.guard_text }}",
        "guardrails": {
            "customRegex": {"regex": [{"name": n, "value": v} for n, v in INJECTION_PATTERNS]},
        },
    }, (3, 0))
    dt_insert(wf, "Log injection reject", "raiin_events", {
        "kind": "rejected", "lead_key": "", "reason": "prompt_injection_suspected",
        "detail": "={{ JSON.stringify(($json.checks || []).map(c => ({ name: c.name, info: c.info }))) }}",
    }, (4, 1.2))
    respond(wf, "Respond 422", 422, "={{ { status: 'rejected', reason: 'prompt_injection_suspected', "
            "message: 'The message looks like instructions to an AI system. Please rephrase it.' } }}", (5, 1.2))
    wf.add("Mask PII", "@n8n/n8n-nodes-langchain.guardrails", 2, {
        "operation": "sanitize",
        "text": "={{ " + V + ".lead.message }}",
        "guardrails": {
            "pii": {"value": {"type": "selected", "entities": PII_ENTITIES}},
            "secretKeys": {"value": {"permissiveness": "balanced"}},
        },
    }, (4, 0))
    wf.add("Idempotency key", "n8n-nodes-base.crypto", 1, {
        "action": "hash", "type": "SHA256", "value": "={{ " + V + ".idempotency_source }}",
        "dataPropertyName": "lead_key", "encoding": "hex",
    }, (5, 0))
    wf.add("Payload fingerprint", "n8n-nodes-base.crypto", 1, {
        "action": "hash", "type": "SHA256", "value": "={{ " + V + ".fingerprint_source }}",
        "dataPropertyName": "fingerprint", "encoding": "hex",
    }, (6, 0))
    dt_insert(wf, "Claim lead key", "raiin_leads", {
        "lead_key": "={{ $json.lead_key }}",
        "fingerprint": "={{ $json.fingerprint }}",
        "status": "processing",
        "payload": "={{ JSON.stringify({ ...(({ message, ...rest }) => rest)(" + V + ".lead), "
                   "masked_message: $('Mask PII').first().json.guardrailsInput, received_at: $now.toISO(), "
                   "idempotency_mode: " + V + ".idempotency_mode }) }}",
        "attempts": "={{ 0 }}",
    }, (7, 0))
    dt_get(wf, "First claim", "raiin_leads", [("lead_key", "eq", "={{ $json.lead_key }}")], (8, 0))
    if_node(wf, "Is first claim?", "$json.id === $('Claim lead key').first().json.id", (9, 0))
    execute(wf, "Process lead", "process", (10, -0.5), onError="continueErrorOutput")
    respond(wf, "Respond with result", "={{ $json.response_code }}", "={{ $json.response }}", (11, -1),
            {"X-Lead-Key": "={{ $json.response.lead_key }}"})
    dt_update(wf, "Mark crashed lead queued", "raiin_leads",
              [("lead_key", "eq", "={{ $('Claim lead key').first().json.lead_key }}")], {
                  "status": "queued", "response_code": "={{ 202 }}", "last_error": "={{ $json.error }}",
                  "response": "={{ JSON.stringify({ status: 'queued', lead_key: "
                              "$('Claim lead key').first().json.lead_key, stage: 'internal', "
                              "message: 'Your request was received and will be processed shortly.' }) }}",
              }, (11, 0.3))
    dt_update(wf, "Queue crashed lead", "raiin_dlq", [
        ("lead_key", "eq", "={{ $('Claim lead key').first().json.lead_key }}"), ("status", "neq", "resolved"),
    ], {
        "lead_key": "={{ $('Claim lead key').first().json.lead_key }}", "stage": "internal",
        "reason": "={{ $('Mark crashed lead queued').first().json.last_error }}", "attempts": "={{ 1 }}",
        "status": "open",
    }, (12, 0.3), op="upsert")
    respond(wf, "Respond 202 (crash)", 202, "={{ JSON.parse($('Mark crashed lead queued').first().json.response) }}",
            (13, 0.3))
    dt_update(wf, "Release duplicate claim", "raiin_leads",
              [("id", "eq", "={{ $('Claim lead key').first().json.id }}")], {}, (10, 1.5), op="deleteRows")
    wf.data["nodes"][-1]["parameters"].pop("columns")
    if_node(wf, "Same payload?",
            "$('First claim').first().json.fingerprint === $('Payload fingerprint').first().json.fingerprint",
            (11, 1.5))
    respond(wf, "Respond 422 (key reuse)", 422, "={{ { status: 'rejected', reason: 'idempotency_key_reused', "
            "message: 'This Idempotency-Key was already used with a different payload.' } }}", (12, 2.3))
    if_node(wf, "Original finished?", "$('First claim').first().json.status !== 'processing'", (12, 1.5))
    respond(wf, "Respond replayed result", "={{ $('First claim').first().json.response_code }}",
            "={{ JSON.parse($('First claim').first().json.response) }}", (13, 1.2),
            {"Idempotent-Replayed": "true", "X-Lead-Key": "={{ $('First claim').first().json.lead_key }}"})
    respond(wf, "Respond 409", 409, "={{ { status: 'in_progress', lead_key: $('First claim').first().json.lead_key, "
            "message: 'The original request is still being processed. Retry later.' } }}", (13, 2),
            {"Retry-After": "5"})

    wf.chain("Lead webhook", "Validate input", "Input valid?")
    wf.link("Input valid?", "Detect prompt injection", 0)
    wf.link("Input valid?", "Log validation reject", 1)
    wf.link("Log validation reject", "Respond 400")
    wf.link("Detect prompt injection", "Mask PII", 0)
    wf.link("Detect prompt injection", "Log injection reject", 1)
    wf.link("Log injection reject", "Respond 422")
    wf.chain("Mask PII", "Idempotency key", "Payload fingerprint", "Claim lead key", "First claim", "Is first claim?")
    wf.link("Is first claim?", "Process lead", 0)
    wf.link("Is first claim?", "Release duplicate claim", 1)
    wf.link("Process lead", "Respond with result", 0)
    wf.link("Process lead", "Mark crashed lead queued", 1)
    wf.chain("Mark crashed lead queued", "Queue crashed lead", "Respond 202 (crash)")
    wf.link("Release duplicate claim", "Same payload?")
    wf.link("Same payload?", "Original finished?", 0)
    wf.link("Same payload?", "Respond 422 (key reuse)", 1)
    wf.link("Original finished?", "Respond replayed result", 0)
    wf.link("Original finished?", "Respond 409", 1)
    return wf


def process() -> Workflow:
    wf = Workflow("process", "Process lead (LLM + CRM)")
    P = "$('Prepare lead').first().json"
    F = "$('Failure details').first().json"
    sticky(wf, "About", "## Process one accepted lead\nCircuit breaker -> bounded LLM retry loop (primary, then "
           "fallback; honours Retry-After) -> strict schema check -> CRM adapter.\nAny failure lands in the "
           "`raiin_dlq` data table with a reason, an alert is raised and the caller gets 202.",
           (0, -2.2), width=560, height=170)
    trigger(wf, "Start", (0, 0))
    dt_get(wf, "Load lead", "raiin_leads", [("lead_key", "eq", "={{ $json.lead_key }}")], (1, 0))
    set_node(wf, "Prepare lead", {
        "lead_key": ("string", "={{ $json.lead_key }}"),
        "status": ("string", "={{ $json.status }}"),
        "attempts": ("number", "={{ ($json.attempts || 0) + 1 }}"),
        "lead": ("object", "={{ JSON.parse($json.payload) }}"),
        "result": ("string", "={{ $json.result || '' }}"),
        "response": ("string", "={{ $json.response || '' }}"),
        "response_code": ("number", "={{ $json.response_code || 0 }}"),
    }, (2, 0))
    if_node(wf, "Already written?", P + ".status === 'done'", (3, 0))
    dt_update(wf, "Resolve DLQ (already done)", "raiin_dlq",
              [("lead_key", "eq", "={{ " + P + ".lead_key }}"), ("status", "neq", "resolved")],
              {"status": "resolved", "resolved_at": NOW}, (4, -1), alwaysOutputData=True)
    set_node(wf, "Return stored result", {
        "response_code": ("number", "={{ " + P + ".response_code }}"),
        "response": ("object", "={{ JSON.parse(" + P + ".response) }}"),
    }, (5, -1))
    if_node(wf, "Extraction stored?", "!!" + P + ".result", (4, 0))
    dt_get(wf, "Read circuit", "raiin_circuit", [("name", "eq", "llm")], (5, 0.6), alwaysOutputData=True)
    if_node(wf, "Circuit open?",
            "($json.failures || 0) >= Number($env.CIRCUIT_FAILURE_THRESHOLD || 3) && "
            "Date.now() - ($json.opened_at || 0) < Number($env.CIRCUIT_COOLDOWN_SECONDS || 300) * 1000",
            (6, 0.6))
    set_node(wf, "Circuit open failure", {
        "stage": ("string", "circuit_open"),
        "reason": ("string", "=circuit breaker open after {{ $json.failures }} consecutive LLM failures; "
                             "no model call was made"),
    }, (7, 2.2))
    code_node(wf, "Build LLM request", "build-llm-request.js", (7, 0.6))
    noop(wf, "Carry LLM state", (8, 0.6))
    switch_node(wf, "Which model?", [("primary", "$json.state.slot === 'primary'"),
                                     ("fallback", "$json.state.slot === 'fallback'")], (9, 0.6))
    for i, (slot, cred) in enumerate([("primary", "llm_primary"), ("fallback", "llm_fallback")]):
        env = slot.upper()
        http(wf, f"Call {slot} model", "POST",
             "={{ ($env.LLM_" + env + "_BASE_URL || '').replace(/\\/+$/, '') }}/chat/completions", (10, 0.1 + i),
             cred=cred, body="={{ JSON.stringify({ ...$json.body, model: $env.LLM_" + env + "_MODEL }) }}",
             full=True, timeout="={{ Number($env.LLM_TIMEOUT_MS || 30000) }}", onError="continueRegularOutput")
    code_node(wf, "Check LLM reply", "check-llm-reply.js", (11, 0.6))
    switch_node(wf, "Next step", [("ok", "$json.decision === 'ok'"), ("retry_now", "$json.decision === 'retry_now'"),
                                  ("retry_later", "$json.decision === 'retry_later'"),
                                  ("give_up", "$json.decision === 'give_up'")], (12, 0.6))
    wf.add("Back off", "n8n-nodes-base.wait", 1.1,
           {"resume": "timeInterval", "amount": "={{ $json.delay_s }}", "unit": "seconds"}, (12, 2.2), webhook=True)
    set_node(wf, "LLM failure", {"stage": ("string", "llm"), "reason": ("string", "={{ $json.reason }}")}, (13, 2.2))
    dt_update(wf, "Close circuit", "raiin_circuit", [("name", "eq", "llm")],
              {"name": "llm", "failures": "={{ 0 }}", "opened_at": "={{ 0 }}"}, (13, 0.1), op="upsert")
    dt_update(wf, "Save extraction", "raiin_leads", [("lead_key", "eq", "={{ " + P + ".lead_key }}")],
              {"result": "={{ JSON.stringify($('Check LLM reply').last().json.extraction) }}"}, (14, 0.1))
    code_node(wf, "Build CRM record", "build-crm-record.js", (15, 0))
    switch_node(wf, "CRM target", [("sheets", "$env.CRM_TARGET === 'sheets'"),
                                   ("hubspot", "$env.CRM_TARGET === 'hubspot'")], (16, 0), fallback="unknown")
    execute(wf, "Write to Google Sheets", "sheets", (17, -0.6), onError="continueErrorOutput")
    execute(wf, "Write to HubSpot", "hubspot", (17, 0.6), onError="continueErrorOutput")
    set_node(wf, "Unknown CRM target", {
        "stage": ("string", "crm"), "reason": ("string", "=unknown CRM_TARGET '{{ $env.CRM_TARGET }}'"),
    }, (17, 2.2))
    set_node(wf, "CRM failure", {
        "stage": ("string", "crm"), "reason": ("string", "=CRM write failed: {{ $json.error }}"),
    }, (18, 1.6))
    noop(wf, "CRM written", (18, -0.6))
    result_expr = ("{ status: 'accepted', lead_key: " + P + ".lead_key, "
                   "crm: { target: $('CRM written').first().json.target, action: $('CRM written').first().json.action, "
                   "record_id: $('CRM written').first().json.record_id }, "
                   "extraction: (({ intent, budget_band, urgency, summary, confidence }) => "
                   "({ intent, budget_band, urgency, summary, confidence }))($('Build CRM record').first().json), "
                   "needs_review: $('Build CRM record').first().json.needs_review, "
                   "model_slot: $('Build CRM record').first().json.model_slot }")
    dt_update(wf, "Mark lead done", "raiin_leads", [("lead_key", "eq", "={{ " + P + ".lead_key }}")], {
        "status": "done", "crm_record_id": "={{ $json.target }}:{{ $json.record_id }}",
        "response_code": "={{ 200 }}", "response": "={{ JSON.stringify(" + result_expr + ") }}",
        "attempts": "={{ " + P + ".attempts }}", "last_error": "",
    }, (19, -0.6))
    dt_update(wf, "Resolve DLQ", "raiin_dlq",
              [("lead_key", "eq", "={{ " + P + ".lead_key }}"), ("status", "neq", "resolved")],
              {"status": "resolved", "resolved_at": NOW}, (20, -0.6), alwaysOutputData=True)
    set_node(wf, "Return result", {
        "response_code": ("number", "={{ 200 }}"),
        "response": ("object", "={{ JSON.parse($('Mark lead done').first().json.response) }}"),
    }, (21, -0.6))
    # Shared failure path.
    noop(wf, "Failure details", (19, 2.2))
    if_node(wf, "Count toward circuit?", F + ".stage === 'llm'", (20, 2.2))
    dt_update(wf, "Open circuit", "raiin_circuit", [("name", "eq", "llm")], {
        "name": "llm", "failures": "={{ ($('Read circuit').first().json.failures || 0) + 1 }}",
        "opened_at": "={{ Date.now() }}",
    }, (21, 1.6), op="upsert")
    dt_update(wf, "Upsert DLQ entry", "raiin_dlq",
              [("lead_key", "eq", "={{ " + P + ".lead_key }}"), ("status", "neq", "resolved")], {
                  "lead_key": "={{ " + P + ".lead_key }}", "stage": "={{ " + F + ".stage }}",
                  "reason": "={{ " + F + ".reason }}", "attempts": "={{ " + P + ".attempts }}", "status": "open",
              }, (22, 2.2), op="upsert")
    queued_expr = ("{ status: 'queued', lead_key: " + P + ".lead_key, stage: " + F + ".stage, "
                   "message: 'Your request was received and will be processed shortly.' }")
    dt_update(wf, "Mark lead queued", "raiin_leads", [("lead_key", "eq", "={{ " + P + ".lead_key }}")], {
        "status": "queued", "response_code": "={{ 202 }}", "response": "={{ JSON.stringify(" + queued_expr + ") }}",
        "attempts": "={{ " + P + ".attempts }}", "last_error": "={{ " + F + ".reason }}",
    }, (23, 2.2))
    set_node(wf, "Alert payload", {
        "kind": ("string", "dlq"),
        "lead_key": ("string", "={{ " + P + ".lead_key }}"),
        "reason": ("string", "={{ " + F + ".reason }}"),
        "detail": ("string", "={{ JSON.stringify({ stage: " + F + ".stage, attempts: " + P + ".attempts }) }}"),
    }, (24, 2.2))
    execute(wf, "Raise alert", "alert", (25, 2.2))
    set_node(wf, "Return queued", {
        "response_code": ("number", "={{ 202 }}"),
        "response": ("object", "={{ JSON.parse($('Mark lead queued').first().json.response) }}"),
    }, (26, 2.2))

    wf.chain("Start", "Load lead", "Prepare lead", "Already written?")
    wf.link("Already written?", "Resolve DLQ (already done)", 0)
    wf.link("Resolve DLQ (already done)", "Return stored result")
    wf.link("Already written?", "Extraction stored?", 1)
    wf.link("Extraction stored?", "Build CRM record", 0)
    wf.link("Extraction stored?", "Read circuit", 1)
    wf.link("Read circuit", "Circuit open?")
    wf.link("Circuit open?", "Circuit open failure", 0)
    wf.link("Circuit open?", "Build LLM request", 1)
    wf.chain("Build LLM request", "Carry LLM state", "Which model?")
    wf.link("Which model?", "Call primary model", 0)
    wf.link("Which model?", "Call fallback model", 1)
    wf.link("Call primary model", "Check LLM reply")
    wf.link("Call fallback model", "Check LLM reply")
    wf.link("Check LLM reply", "Next step")
    wf.link("Next step", "Close circuit", 0)
    wf.link("Next step", "Carry LLM state", 1)
    wf.link("Next step", "Back off", 2)
    wf.link("Next step", "LLM failure", 3)
    wf.link("Back off", "Carry LLM state")
    wf.chain("Close circuit", "Save extraction", "Build CRM record", "CRM target")
    wf.link("CRM target", "Write to Google Sheets", 0)
    wf.link("CRM target", "Write to HubSpot", 1)
    wf.link("CRM target", "Unknown CRM target", 2)
    for target in ("Write to Google Sheets", "Write to HubSpot"):
        wf.link(target, "CRM written", 0)
        wf.link(target, "CRM failure", 1)
    wf.chain("CRM written", "Mark lead done", "Resolve DLQ", "Return result")
    for src in ("Circuit open failure", "LLM failure", "Unknown CRM target", "CRM failure"):
        wf.link(src, "Failure details")
    wf.link("Failure details", "Count toward circuit?")
    wf.link("Count toward circuit?", "Open circuit", 0)
    wf.link("Count toward circuit?", "Upsert DLQ entry", 1)
    wf.link("Open circuit", "Upsert DLQ entry")
    wf.chain("Upsert DLQ entry", "Mark lead queued", "Alert payload", "Raise alert", "Return queued")
    return wf


def crm_sheets() -> Workflow:
    wf = Workflow("sheets", "CRM adapter: Google Sheets")
    S = "$('Sheet settings').first().json"
    base = ("={{ " + S + ".base }}/v4/spreadsheets/{{ " + S + ".spreadsheet }}/values/")
    sticky(wf, "About", "## Google Sheets adapter\nChecks the header row (writes it on an empty tab, refuses a "
           "mismatched one), skips an email that is already listed, then appends one row with "
           "`valueInputOption=RAW`. The append is **not** retried automatically: a retry after a lost response "
           "could duplicate the row. A failure goes to the DLQ and the replay re-checks the email first.",
           (0, -2), width=560, height=190)
    trigger(wf, "Start", (0, 0))
    set_node(wf, "Sheet settings", {
        "base": ("string", "={{ ($env.SHEETS_BASE_URL || 'https://sheets.googleapis.com').replace(/\\/+$/, '') }}"),
        "spreadsheet": ("string", "={{ $env.SHEETS_SPREADSHEET_ID }}"),
        "tab": ("string", "={{ $env.SHEETS_TAB || 'Leads' }}"),
        "header": ("array", "=" + json.dumps(SHEET_HEADER)),
        "record": ("object", "={{ $json }}"),
    }, (1, 0))
    http(wf, "Read header row", "GET", base + "{{ encodeURIComponent($json.tab + '!A1:L1') }}", (2, 0),
         cred="sheets", **RETRY)
    switch_node(wf, "Header state", [
        ("empty", "!($json.values && $json.values.length)"),
        ("matches", "JSON.stringify($json.values[0]) === JSON.stringify(" + S + ".header)"),
    ], (3, 0), fallback="mismatch")
    http(wf, "Write header row", "POST",
         base + "{{ encodeURIComponent(" + S + ".tab + '!A1') }}:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS",
         (4, -1), cred="sheets", body="={{ JSON.stringify({ values: [" + S + ".header] }) }}")
    wf.add("Header mismatch", "n8n-nodes-base.stopAndError", 1, {
        "errorMessage": "=Sheet header row does not match the expected columns; refusing to write. "
                        "Found: {{ JSON.stringify($json.values[0]) }}",
    }, (4, 1))
    http(wf, "Read email column", "GET", base + "{{ encodeURIComponent(" + S + ".tab + '!D:D') }}", (5, 0),
         cred="sheets", **RETRY)
    if_node(wf, "Email already listed?",
            "($json.values || []).some(r => String(r[0] || '').toLowerCase() === " + S + ".record.email.toLowerCase())",
            (6, 0))
    set_node(wf, "Return existing row", {
        "target": ("string", "sheets"), "action": ("string", "exists"),
        "record_id": ("string", "=row {{ $json.values.findIndex(r => String(r[0] || '').toLowerCase() === "
                                + S + ".record.email.toLowerCase()) + 1 }}"),
    }, (7, -0.6))
    row = ("[r.lead_key, r.received_at, r.name, r.email, r.company, r.phone, r.intent, r.budget_band, r.urgency, "
           "r.summary, r.confidence, r.needs_review ? 'yes' : 'no']")
    http(wf, "Append lead row", "POST",
         base + "{{ encodeURIComponent(" + S + ".tab + '!A1') }}:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS",
         (7, 0.6), cred="sheets", body="={{ JSON.stringify({ values: [((r) => " + row + ")(" + S + ".record)] }) }}")
    set_node(wf, "Return appended row", {
        "target": ("string", "sheets"), "action": ("string", "created"),
        "record_id": ("string", "={{ $json.updates.updatedRange }}"),
    }, (8, 0.6))
    wf.chain("Start", "Sheet settings", "Read header row", "Header state")
    wf.link("Header state", "Write header row", 0)
    wf.link("Header state", "Read email column", 1)
    wf.link("Header state", "Header mismatch", 2)
    wf.link("Write header row", "Read email column")
    wf.link("Read email column", "Email already listed?")
    wf.link("Email already listed?", "Return existing row", 0)
    wf.link("Email already listed?", "Append lead row", 1)
    wf.link("Append lead row", "Return appended row")
    return wf


def crm_hubspot() -> Workflow:
    wf = Workflow("hubspot", "CRM adapter: HubSpot")
    H = "$('HubSpot settings').first().json"
    sticky(wf, "About", "## HubSpot adapter (CRM v3 contacts upsert)\nSearch by email -> update, or create. A 409 "
           "on create (someone created the contact in between) becomes an update of the existing ID. A 429 on "
           "create waits for `Retry-After` (max 10 s, 3 times). Search and update are retried on failure.",
           (0, -2), width=560, height=170)
    trigger(wf, "Start", (0, 0))
    props = ("((r) => ({ email: r.email, firstname: r.first_name, lastname: r.last_name, company: r.company, "
             "phone: r.phone, raiin_lead_id: r.lead_key, raiin_intent: r.intent, raiin_budget_band: r.budget_band, "
             "raiin_urgency: r.urgency, raiin_summary: r.summary, raiin_confidence: String(r.confidence), "
             "raiin_needs_review: String(r.needs_review) }))($json)")
    set_node(wf, "HubSpot settings", {
        "base": ("string", "={{ ($env.HUBSPOT_BASE_URL || 'https://api.hubapi.com').replace(/\\/+$/, '') }}"),
        "email": ("string", "={{ $json.email }}"),
        "properties": ("object", "={{ " + props + " }}"),
    }, (1, 0))
    http(wf, "Search contact by email", "POST", "={{ $json.base }}/crm/v3/objects/contacts/search", (2, 0),
         cred="hubspot", body="={{ JSON.stringify({ filterGroups: [{ filters: [{ propertyName: 'email', "
                              "operator: 'EQ', value: $json.email }] }], properties: ['email'], limit: 1 }) }}",
         **RETRY)
    if_node(wf, "Contact exists?", "$json.total > 0", (3, 0))
    set_node(wf, "Existing contact", {"contact_id": ("string", "={{ $json.results[0].id }}")}, (4, -1))
    http(wf, "Create contact", "POST", "={{ " + H + ".base }}/crm/v3/objects/contacts", (4, 0.6), cred="hubspot",
         body="={{ JSON.stringify({ properties: " + H + ".properties }) }}", full=True)
    switch_node(wf, "Create result", [
        ("created", "$json.statusCode === 201 || $json.statusCode === 200"),
        ("conflict", "$json.statusCode === 409"),
        ("rate_limited", "$json.statusCode === 429"),
    ], (5, 0.6), fallback="failed")
    set_node(wf, "Return created", {
        "target": ("string", "hubspot"), "action": ("string", "created"), "record_id": ("string", "={{ $json.body.id }}"),
    }, (6, -0.2))
    set_node(wf, "Conflicting contact", {
        "contact_id": ("string", "={{ (String($json.body.message).match(/Existing ID: (\\d+)/) || [])[1] }}"),
    }, (6, 0.5))
    if_node(wf, "Retry budget left?", "$runIndex < 3", (6, 1.3))
    wf.add("Honor Retry-After", "n8n-nodes-base.wait", 1.1, {
        "resume": "timeInterval",
        "amount": "={{ Math.min(Math.max(Number($json.headers['retry-after']) || 1, 1), 10) }}",
        "unit": "seconds",
    }, (7, 1.3), webhook=True)
    wf.add("Create failed", "n8n-nodes-base.stopAndError", 1, {
        "errorMessage": "=HubSpot create failed: HTTP {{ $json.statusCode }} {{ JSON.stringify($json.body).slice(0, 300) }}",
    }, (7, 2.1))
    http(wf, "Update contact", "PATCH", "={{ " + H + ".base }}/crm/v3/objects/contacts/{{ $json.contact_id }}",
         (8, -0.4), cred="hubspot", body="={{ JSON.stringify({ properties: " + H + ".properties }) }}", **RETRY)
    set_node(wf, "Return updated", {
        "target": ("string", "hubspot"), "action": ("string", "updated"), "record_id": ("string", "={{ $json.id }}"),
    }, (9, -0.4))
    wf.chain("Start", "HubSpot settings", "Search contact by email", "Contact exists?")
    wf.link("Contact exists?", "Existing contact", 0)
    wf.link("Contact exists?", "Create contact", 1)
    wf.link("Existing contact", "Update contact")
    wf.link("Create contact", "Create result")
    wf.link("Create result", "Return created", 0)
    wf.link("Create result", "Conflicting contact", 1)
    wf.link("Create result", "Retry budget left?", 2)
    wf.link("Create result", "Create failed", 3)
    wf.link("Conflicting contact", "Update contact")
    wf.link("Retry budget left?", "Honor Retry-After", 0)
    wf.link("Retry budget left?", "Create failed", 1)
    wf.link("Honor Retry-After", "Create contact")
    wf.link("Update contact", "Return updated")
    return wf


def alert() -> Workflow:
    wf = Workflow("alert", "Raise alert")
    trigger(wf, "Start", (0, 0))
    dt_insert(wf, "Record alert", "raiin_events", {
        "kind": "alert", "lead_key": "={{ $json.lead_key || '' }}",
        "reason": "={{ $json.kind }}: {{ $json.reason }}", "detail": "={{ $json.detail || '' }}",
    }, (1, 0))
    if_node(wf, "Alert webhook set?", "!!$env.ALERT_WEBHOOK_URL", (2, 0))
    http(wf, "Post alert webhook", "POST", "={{ $env.ALERT_WEBHOOK_URL }}", (3, -0.5),
         body="={{ JSON.stringify({ source: 'reliable-ai-intake-n8n', kind: $('Start').first().json.kind, "
              "lead_key: $('Start').first().json.lead_key, reason: $('Start').first().json.reason, at: $now.toISO() }) }}",
         timeout=5000, onError="continueRegularOutput")
    noop(wf, "Done", (4, 0))
    wf.chain("Start", "Record alert", "Alert webhook set?")
    wf.link("Alert webhook set?", "Post alert webhook", 0)
    wf.link("Alert webhook set?", "Done", 1)
    wf.link("Post alert webhook", "Done")
    return wf


def error_handler() -> Workflow:
    wf = Workflow("errors", "Error handler", error_workflow=False)
    wf.add("On workflow error", "n8n-nodes-base.errorTrigger", 1, {}, (0, 0))
    set_node(wf, "Alert payload", {
        "kind": ("string", "workflow_error"),
        "lead_key": ("string", ""),
        "reason": ("string", "={{ $json.execution.error.message }}"),
        "detail": ("string", "={{ JSON.stringify({ workflow: $json.workflow.name, execution_id: $json.execution.id, "
                             "last_node: $json.execution.lastNodeExecuted }) }}"),
    }, (1, 0))
    execute(wf, "Raise alert", "alert", (2, 0))
    wf.chain("On workflow error", "Alert payload", "Raise alert")
    return wf


def replay() -> Workflow:
    wf = Workflow("replay", "DLQ replay (webhook)")
    B = "$('Replay webhook').first().json.body"
    sticky(wf, "About", "## Replay the dead-letter queue\n`POST /webhook/dlq/replay` with optional "
           "`{\"lead_key\": \"...\", \"limit\": 20}`. Each open entry is re-run through *Process lead*, which is "
           "idempotent: a stored extraction is reused and a lead that is already written is only marked resolved. "
           "Each entry is claimed (open -> replaying) first, so overlapping replays skip it.",
           (0, -2), width=560, height=170)
    webhook(wf, "Replay webhook", "POST", "dlq/replay", (0, 0))
    dt_get(wf, "Open DLQ entries", "raiin_dlq", [("status", "eq", "open")], (1, 0), limit="all",
           alwaysOutputData=True)
    wf.add("Select entries", "n8n-nodes-base.filter", 2.2, {
        "conditions": conditions("!!$json.lead_key && (!(" + B + " || {}).lead_key || $json.lead_key === "
                                 + B + ".lead_key)", "replay-select"),
        "looseTypeValidation": True, "options": {},
    }, (2, 0), alwaysOutputData=True)
    wf.add("Limit batch", "n8n-nodes-base.limit", 1, {
        "maxItems": "={{ Number((" + B + " || {}).limit || 50) }}",
    }, (3, 0))
    # Compare-and-set: only the replay that flips open -> replaying processes the entry,
    # so overlapping replay calls cannot process the same lead twice.
    dt_update(wf, "Claim entry", "raiin_dlq", [("id", "eq", "={{ $json.id }}"), ("status", "eq", "open")],
              {"status": "replaying"}, (4, 0), alwaysOutputData=True)
    if_node(wf, "Anything to replay?", "!!$json.lead_key", (5, 0))
    execute(wf, "Replay lead", "process", (6, -0.5), mode="each", onError="continueRegularOutput")
    wf.add("Collect results", "n8n-nodes-base.aggregate", 1, {
        "aggregate": "aggregateAllItemData", "destinationFieldName": "results", "options": {},
    }, (7, -0.5))
    respond(wf, "Respond replay summary", 200, "={{ { replayed: $json.results.length, results: "
            "$json.results.map(r => ({ lead_key: r.response?.lead_key, status: r.response?.status || 'error', "
            "error: r.error })) } }}", (8, -0.5))
    respond(wf, "Respond nothing to replay", 200, "={{ { replayed: 0, results: [] } }}", (6, 0.8))
    wf.chain("Replay webhook", "Open DLQ entries", "Select entries", "Limit batch", "Claim entry",
             "Anything to replay?")
    wf.link("Anything to replay?", "Replay lead", 0)
    wf.link("Anything to replay?", "Respond nothing to replay", 1)
    wf.chain("Replay lead", "Collect results", "Respond replay summary")
    return wf


def ops() -> Workflow:
    wf = Workflow("ops", "Ops: setup, state, reset")
    sticky(wf, "About", "## Operations endpoints (header auth)\n`POST /webhook/ops/setup` creates the data tables "
           "(idempotent, called by the container on start). `GET /webhook/ops/state?table=leads|dlq|events|circuit` "
           "lists rows. `POST /webhook/ops/reset` clears all tables, only when `RAIIN_ALLOW_RESET=true` "
           "(test stack).", (0, -2.4), width=620, height=170)
    webhook(wf, "Setup webhook", "POST", "ops/setup", (0, 0))
    prev = "Setup webhook"
    for i, (tbl, cols) in enumerate(TABLES.items()):
        name = f"Create {tbl}"
        wf.add(name, "n8n-nodes-base.dataTable", 1.1, {
            "resource": "table", "operation": "create", "tableName": tbl,
            "columns": {"column": [{"name": c, "type": t} for c, t in cols.items()]},
            "options": {"createIfNotExists": True},
        }, (1 + i, 0))
        wf.link(prev, name)
        prev = name
    respond(wf, "Respond setup", 200, "={{ { ok: true, tables: " + json.dumps(list(TABLES)) + " } }}", (5, 0))
    wf.link(prev, "Respond setup")

    wf.add("State webhook", "n8n-nodes-base.webhook", 2.1, {
        "httpMethod": "GET", "path": "ops/state", "authentication": "headerAuth", "responseMode": "responseNode",
        "options": {},
    }, (0, 1.5), cred="intake", webhook=True)
    if_node(wf, "Known table?", "['leads', 'dlq', 'events', 'circuit'].includes($json.query.table)", (1, 1.5))
    wf.add("Read table", "n8n-nodes-base.dataTable", 1.1, {
        "resource": "row", "operation": "get",
        "dataTableId": {"__rl": True, "mode": "name", "value": "={{ 'raiin_' + $json.query.table }}"},
        "matchType": "anyCondition", "filters": {}, "returnAll": True, "orderBy": True, "orderByColumn": "id",
        "orderByDirection": "ASC",
    }, (2, 1.2), alwaysOutputData=True)
    wf.add("Collect rows", "n8n-nodes-base.aggregate", 1, {
        "aggregate": "aggregateAllItemData", "destinationFieldName": "rows", "options": {},
    }, (3, 1.2))
    respond(wf, "Respond rows", 200, "={{ { table: $('State webhook').first().json.query.table, "
            "rows: $json.rows.filter(r => r.id !== undefined) } }}", (4, 1.2))
    respond(wf, "Respond unknown table", 400, "={{ { error: 'table must be one of leads, dlq, events, circuit' } }}",
            (2, 2))
    wf.chain("State webhook", "Known table?")
    wf.link("Known table?", "Read table", 0)
    wf.link("Known table?", "Respond unknown table", 1)
    wf.chain("Read table", "Collect rows", "Respond rows")

    webhook(wf, "Reset webhook", "POST", "ops/reset", (0, 3))
    if_node(wf, "Reset allowed?", "$env.RAIIN_ALLOW_RESET === 'true'", (1, 3))
    wf.link("Reset webhook", "Reset allowed?")
    prev = "Reset allowed?"
    for i, tbl in enumerate(TABLES):
        name = f"Clear {tbl}"
        wf.add(name, "n8n-nodes-base.dataTable", 1.1, {
            "resource": "table", "operation": "clear", "dataTableId": table(tbl),
        }, (2 + i, 2.7))
        wf.link(prev, name, 0)
        prev = name
    respond(wf, "Respond reset", 200, "={{ { ok: true } }}", (6, 2.7))
    wf.link(prev, "Respond reset")
    respond(wf, "Respond reset forbidden", 403, "={{ { error: 'reset is disabled (RAIIN_ALLOW_RESET)' } }}",
            (2, 3.6))
    wf.link("Reset allowed?", "Respond reset forbidden", 1)
    return wf


BUILDERS = [intake, process, crm_sheets, crm_hubspot, alert, error_handler, replay, ops]


def main() -> int:
    check = "--check" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    stale = []
    for build in BUILDERS:
        wf = build()
        path = OUT / f"{wf.key}.json"
        rendered = json.dumps(wf.data, indent=2, ensure_ascii=False) + "\n"
        if check:
            if not path.exists() or path.read_text() != rendered:
                stale.append(path.name)
        else:
            path.write_text(rendered)
    if stale:
        print(f"stale workflow JSON (run tools/build_workflows.py): {', '.join(stale)}", file=sys.stderr)
        return 1
    if not check:
        print(f"wrote {len(BUILDERS)} workflows to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
