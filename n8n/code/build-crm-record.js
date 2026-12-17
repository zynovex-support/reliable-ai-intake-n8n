// Merge trusted form fields with the validated extraction into one CRM record.
// Every text value is neutralised against spreadsheet formula injection (OWASP CSV injection):
// a value starting with = + - @ tab or carriage return gets a leading apostrophe.
const prep = $('Prepare lead').first().json;
const fromLlm = $('Check LLM reply').isExecuted ? $('Check LLM reply').last().json : null;
const extraction = prep.result ? JSON.parse(prep.result) : fromLlm.extraction;
const lead = prep.lead;

const safe = (v) => {
  const s = v === undefined || v === null ? '' : String(v);
  return /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
};
const reviewBelow = Number($env.REVIEW_CONFIDENCE_THRESHOLD || 0.6);
const [firstName, ...rest] = lead.name.split(' ');

return [
  {
    json: {
      lead_key: prep.lead_key,
      received_at: lead.received_at,
      name: safe(lead.name),
      first_name: safe(firstName),
      last_name: safe(rest.join(' ')),
      email: safe(lead.email),
      company: safe(lead.company),
      phone: safe(lead.phone),
      intent: extraction.intent,
      budget_band: extraction.budget_band,
      urgency: extraction.urgency,
      summary: safe(extraction.summary),
      confidence: extraction.confidence,
      needs_review: extraction.confidence < reviewBelow || ['other', 'spam'].includes(extraction.intent),
      model_slot: prep.result ? 'stored' : fromLlm.model_slot,
    },
  },
];
