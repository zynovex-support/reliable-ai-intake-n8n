// Build one OpenTelemetry span (OTLP/HTTP JSON) that summarises a lead: outcome, model, attempts,
// fallback flag, latency, tokens and cost. If the caller sent a W3C traceparent, the span joins that
// trace (n8n's own workflow spans use the same parent), so one trace shows the whole lead.
const input = $('Start').first().json;
const response = input.response || {};
const row = $input.first().json;
let payload = {};
try {
  payload = JSON.parse(row.payload || '{}');
} catch (e) {
  payload = {};
}

const hex = (n) => Array.from({ length: n }, () => Math.floor(Math.random() * 16).toString(16)).join('');
const parent = /^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$/.exec(payload.traceparent || '');
const startMs = Number(payload.received_ms) || Date.now();
const nanos = (ms) => (BigInt(Math.round(ms)) * 1000000n).toString();

const llm = response.llm || {};
const attributes = {
  'lead.key': response.lead_key || row.lead_key || '',
  'lead.status': response.status || '',
  'http.response.status_code': Number(input.response_code) || 0,
  'lead.stage': response.stage || '',
  'crm.target': response.crm?.target || '',
  'crm.action': response.crm?.action || '',
  'llm.model_slot': llm.model_slot || response.model_slot || '',
  'llm.model': llm.model || '',
  'llm.calls': Number(llm.calls) || 0,
  'llm.fallback_used': llm.fallback_used === true,
  'llm.latency_ms': Number(llm.latency_ms) || 0,
  'llm.tokens.input': Number(llm.tokens_in) || 0,
  'llm.tokens.output': Number(llm.tokens_out) || 0,
  'llm.cost_usd': Number(llm.cost_usd) || 0,
  'lead.intent': response.extraction?.intent || '',
};
const toOtlp = (value) =>
  typeof value === 'boolean'
    ? { boolValue: value }
    : typeof value === 'number'
      ? Number.isInteger(value) ? { intValue: String(value) } : { doubleValue: value }
      : { stringValue: String(value) };

const ok = ['accepted', 'pending_approval'].includes(response.status);
const span = {
  traceId: parent ? parent[1] : hex(32),
  spanId: hex(16),
  name: `lead ${response.status || 'unknown'}`,
  kind: 2,
  startTimeUnixNano: nanos(startMs),
  endTimeUnixNano: nanos(Math.max(Date.now(), startMs + 1)),
  // Empty strings are left out (for example lead.stage on an accepted lead) instead of showing as blanks.
  attributes: Object.entries(attributes)
    .filter(([, value]) => value !== '')
    .map(([key, value]) => ({ key, value: toOtlp(value) })),
  status: { code: ok ? 1 : 2, message: ok ? '' : response.stage || response.status || '' },
};
if (parent) span.parentSpanId = parent[2];

return [
  {
    json: {
      otlp: {
        resourceSpans: [
          {
            resource: { attributes: [{ key: 'service.name', value: { stringValue: 'raiin-lead-intake' } }] },
            scopeSpans: [{ scope: { name: 'reliable-ai-intake-n8n' }, spans: [span] }],
          },
        ],
      },
      trace_id: span.traceId,
    },
  },
];
