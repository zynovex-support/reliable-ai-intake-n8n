// Classify the last LLM HTTP response, validate the JSON against the schema and decide the
// next step of the bounded retry loop: ok | retry_now | retry_later | give_up.
const carried = $('Carry LLM state').last().json;
const state = JSON.parse(JSON.stringify(carried.state));
const res = $input.first().json;

const num = (v, d) => (v === undefined || v === null || v === '' || isNaN(Number(v)) ? d : Number(v));
const cfg = {
  attempts: { primary: num($env.LLM_PRIMARY_ATTEMPTS, 3), fallback: num($env.LLM_FALLBACK_ATTEMPTS, 2) },
  backoffBase: num($env.LLM_BACKOFF_BASE_SECONDS, 1),
  backoffMax: num($env.LLM_BACKOFF_MAX_SECONDS, 8),
  retryAfterCap: num($env.LLM_RETRY_AFTER_CAP_SECONDS, 20),
  deadline: num($env.LLM_DEADLINE_SECONDS, 60),
  timeout: num($env.LLM_TIMEOUT_MS, 30000) / 1000,
};

const ENUMS = {
  intent: ['new_project', 'support', 'partnership', 'job_application', 'spam', 'other'],
  budget_band: ['unknown', 'under_5k', '5k_20k', '20k_50k', 'over_50k'],
  urgency: ['low', 'medium', 'high'],
};

function validate(o) {
  const errs = [];
  if (o === null || typeof o !== 'object' || Array.isArray(o)) return ['not a JSON object'];
  const allowed = [...Object.keys(ENUMS), 'summary', 'confidence'];
  for (const k of Object.keys(o)) if (!allowed.includes(k)) errs.push(`unexpected field ${k}`);
  for (const [k, values] of Object.entries(ENUMS)) {
    if (!values.includes(o[k])) errs.push(`${k} must be one of ${values.join('|')}`);
  }
  if (typeof o.summary !== 'string' || !o.summary.trim()) errs.push('summary must be a non-empty string');
  else if (o.summary.length > 300) errs.push('summary longer than 300 characters');
  if (typeof o.confidence !== 'number' || !(o.confidence >= 0 && o.confidence <= 1)) {
    errs.push('confidence must be a number from 0 to 1');
  }
  return errs;
}

function parseRetryAfter(value) {
  if (value === undefined || value === null || value === '') return null;
  const seconds = Number(value);
  if (!isNaN(seconds)) return Math.max(0, seconds);
  const date = Date.parse(value);
  return isNaN(date) ? null : Math.max(0, Math.ceil((date - Date.now()) / 1000));
}

// 1. What happened on this call?
let kind;
let detail;
let retryAfter = null;
let extraction = null;
const status = res.statusCode;
if (status === undefined) {
  kind = 'transient';
  detail = `request failed: ${String(res.error?.message || res.error || 'no response').slice(0, 160)}`;
} else if (status === 429) {
  kind = 'rate_limited';
  retryAfter = parseRetryAfter((res.headers || {})['retry-after']);
  detail = `HTTP 429 (Retry-After: ${retryAfter === null ? 'none' : retryAfter + 's'})`;
} else if (status >= 500 || status === 408) {
  kind = 'transient';
  detail = `HTTP ${status}`;
} else if (status >= 400) {
  kind = 'fatal';
  detail = `HTTP ${status}: ${JSON.stringify(res.body).slice(0, 160)}`;
} else {
  const content = res.body?.choices?.[0]?.message?.content;
  if (typeof content !== 'string' || !content.trim()) {
    kind = 'bad_output';
    const finish = res.body?.choices?.[0]?.finish_reason;
    detail = finish && finish !== 'stop' ? `empty content (finish_reason=${finish})` : 'empty content';
  } else {
    let parsed;
    try {
      parsed = JSON.parse(content.trim().replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, ''));
    } catch (e) {
      parsed = undefined;
    }
    if (parsed === undefined) {
      kind = 'bad_output';
      detail = 'content is not JSON';
    } else {
      const errs = validate(parsed);
      if (errs.length) {
        kind = 'bad_output';
        detail = `schema: ${errs.join('; ')}`.slice(0, 300);
      } else {
        kind = 'ok';
        detail = 'valid';
        extraction = {
          intent: parsed.intent,
          budget_band: parsed.budget_band,
          urgency: parsed.urgency,
          summary: parsed.summary.trim(),
          confidence: parsed.confidence,
        };
      }
    }
  }
}

state.calls += 1;
state.history.push({ slot: state.slot, attempt: state.attempt, status: status ?? null, kind, detail });

// Token usage and cost across all calls. Cost comes from a gateway cost header when present
// (x-litellm-response-cost), otherwise from LLM_PRICE_*_PER_MTOK if configured.
const usage = res.body?.usage || {};
const usedSlot = state.slot;
state.tokens_in = (state.tokens_in || 0) + (Number(usage.prompt_tokens) || 0);
state.tokens_out = (state.tokens_out || 0) + (Number(usage.completion_tokens) || 0);
const headerCost = Number((res.headers || {})['x-litellm-response-cost']);
const priceIn = Number($env[`LLM_${usedSlot.toUpperCase()}_PRICE_INPUT_PER_MTOK`]) || 0;
const priceOut = Number($env[`LLM_${usedSlot.toUpperCase()}_PRICE_OUTPUT_PER_MTOK`]) || 0;
const callCost = !isNaN(headerCost) && (res.headers || {})['x-litellm-response-cost'] !== undefined
  ? headerCost
  : ((Number(usage.prompt_tokens) || 0) * priceIn + (Number(usage.completion_tokens) || 0) * priceOut) / 1e6;
state.cost_usd = (state.cost_usd || 0) + callCost;

// 2. What next?
let decision = 'ok';
let delay = 0;
let reason = '';
if (kind !== 'ok') {
  const limit = cfg.attempts[state.slot];
  const tooLong = kind === 'rate_limited' && retryAfter !== null && retryAfter > cfg.retryAfterCap;
  if (kind !== 'fatal' && !tooLong && state.attempt < limit) {
    const backoff = Math.min(cfg.backoffBase * 2 ** (state.attempt - 1), cfg.backoffMax);
    delay = kind === 'rate_limited' && retryAfter !== null ? retryAfter : backoff;
    state.attempt += 1;
    decision = 'retry';
  } else if (state.slot === 'primary' && cfg.attempts.fallback > 0) {
    state.slot = 'fallback';
    state.attempt = 1;
    decision = 'retry';
  } else {
    decision = 'give_up';
    reason = 'all model attempts failed';
  }
  // The next call must be able to finish (wait + full timeout) inside the deadline.
  if (decision === 'retry' && Date.now() + (delay + cfg.timeout) * 1000 - state.started_at > cfg.deadline * 1000) {
    decision = 'give_up';
    reason = `deadline of ${cfg.deadline}s reached`;
  }
}

const summary = state.history.map((h) => `${h.slot}#${h.attempt}: ${h.detail}`).join(' | ');
const llm = {
  model_slot: usedSlot,
  model: $env[`LLM_${usedSlot.toUpperCase()}_MODEL`] || null,
  calls: state.calls,
  fallback_used: usedSlot === 'fallback',
  latency_ms: Date.now() - state.started_at,
  tokens_in: state.tokens_in,
  tokens_out: state.tokens_out,
  cost_usd: Number(state.cost_usd.toFixed(8)),
};
return [
  {
    json: {
      lead_key: carried.lead_key,
      body: carried.body,
      state,
      decision: decision === 'retry' ? (delay > 0 ? 'retry_later' : 'retry_now') : decision,
      delay_s: delay,
      model_slot: extraction ? state.slot : null,
      extraction,
      llm,
      reason: decision === 'give_up' ? `${reason}: ${summary}`.slice(0, 1000) : '',
    },
  },
];
