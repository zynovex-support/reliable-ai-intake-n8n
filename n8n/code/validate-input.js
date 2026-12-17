// Validate and normalize one webhook submission. Never throws: invalid input becomes
// { valid: false, errors: [...] } so the workflow can answer 400 with every problem at once.
const LIMITS = { name: 120, email: 254, company: 160, phone: 32, message: 4000, source: 200 };
const MAX_BODY_CHARS = 20000;

const req = $input.first().json;
const body = req.body;
const headers = req.headers || {};
const errors = [];

const clean = (v) =>
  typeof v === 'string' ? v.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g, '').trim() : v;

function field(name, { required = false, min = 1 } = {}) {
  const value = clean(body[name]);
  if (value === undefined || value === null || value === '') {
    if (required) errors.push({ field: name, error: 'required' });
    return '';
  }
  if (typeof value !== 'string') {
    errors.push({ field: name, error: 'must be a string' });
    return '';
  }
  if (value.length < min) errors.push({ field: name, error: `must be at least ${min} characters` });
  if (value.length > LIMITS[name]) errors.push({ field: name, error: `must be at most ${LIMITS[name]} characters` });
  return value;
}

if (body === null || typeof body !== 'object' || Array.isArray(body)) {
  return [{ json: { valid: false, errors: [{ field: 'body', error: 'expected a JSON object' }] } }];
}
if (JSON.stringify(body).length > MAX_BODY_CHARS) {
  return [{ json: { valid: false, errors: [{ field: 'body', error: `larger than ${MAX_BODY_CHARS} characters` }] } }];
}

const name = field('name', { required: true }).replace(/\s+/g, ' ');
const email = field('email', { required: true }).toLowerCase();
const company = field('company').replace(/\s+/g, ' ');
const phone = field('phone');
const message = field('message', { required: true, min: 10 });
const source = field('source');

// First character must be a letter or digit, so a valid email can never start a spreadsheet formula.
const EMAIL = /^[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.[a-z]{2,24}$/;
if (email && !EMAIL.test(email)) errors.push({ field: 'email', error: 'invalid email address' });
if (phone && !/^\+?[0-9 ().-]{6,31}$/.test(phone)) errors.push({ field: 'phone', error: 'invalid phone number' });

const idempotencyKey = headers['idempotency-key'];
if (idempotencyKey !== undefined && !/^[A-Za-z0-9_.:-]{8,128}$/.test(idempotencyKey)) {
  errors.push({ field: 'Idempotency-Key', error: '8-128 characters from A-Z a-z 0-9 _ . : -' });
}

if (errors.length) return [{ json: { valid: false, errors } }];

// W3C trace context from the caller, if any: lets the lead span join the caller's trace.
const traceparent = /^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$/.test(headers.traceparent || '') ? headers.traceparent : '';

// The fingerprint identifies the content; the idempotency source identifies the request.
const fingerprintSource = [email, name, company, phone, message.replace(/\s+/g, ' ').toLowerCase()].join('\n');
return [
  {
    json: {
      valid: true,
      errors: [],
      lead: { name, email, company, phone, message, source },
      guard_text: [name, company, message].filter(Boolean).join('\n'),
      fingerprint_source: fingerprintSource,
      idempotency_source: idempotencyKey ? `header:${idempotencyKey}` : `body:${fingerprintSource}`,
      idempotency_mode: idempotencyKey ? 'header' : 'payload_hash',
      traceparent,
      received_ms: Date.now(),
    },
  },
];
