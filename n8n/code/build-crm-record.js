// Merge trusted form fields with the validated extraction into one CRM record.
// Every text value is neutralised against spreadsheet formula injection (OWASP CSV injection).
const prep = $('Prepare lead').first().json;
const fromLlm = $('Check LLM reply').isExecuted ? $('Check LLM reply').last().json : null;
const extraction = prep.result ? JSON.parse(prep.result) : fromLlm.extraction;
const lead = prep.lead;

// Prefix everything a spreadsheet could treat as a formula (OWASP CSV injection): values starting
// with = @ tab or CR, and values starting with + or - unless the whole value is a plain number or
// phone number ("+1 555 0100", "-15"). "+1+cmd|..." or "-2+3+cmd|..." are still prefixed.
const safe = (v) => {
  const s = v === undefined || v === null ? '' : String(v);
  if (/^[=@\t\r]/.test(s)) return `'${s}`;
  if (/^[+-]/.test(s) && !/^[+-][\d\s().-]*$/.test(s)) return `'${s}`;
  return s;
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
      llm: prep.result ? null : fromLlm.llm,
    },
  },
];
