// Implements the MCP tools over the data tables. Read-only, except that replay_dead_letter only
// *requests* a replay: the replay itself runs after a human approves it (see "Lead approval").
// Emails are partially masked: an agent can recognise a lead without copying the address around.
const args = $('Start').first().json;
const leads = $('Load leads').all().map((i) => i.json).filter((r) => r.id !== undefined);
const dlq = $('Load dead letters').all().map((i) => i.json).filter((r) => r.id !== undefined);
const approvals = $('Load approvals').all().map((i) => i.json).filter((r) => r.id !== undefined);

const maskEmail = (email) => {
  const [user, domain] = String(email || '').split('@');
  return domain ? `${user.slice(0, 1)}***@${domain}` : '';
};
const parse = (text) => {
  try {
    return JSON.parse(text || 'null');
  } catch (e) {
    return null;
  }
};
const view = (row) => {
  const p = parse(row.payload) || {};
  const r = parse(row.result) || {};
  return {
    lead_key: row.lead_key,
    status: row.status,
    received_at: p.received_at || row.createdAt,
    name: p.name,
    email: maskEmail(p.email),
    company: p.company || '',
    intent: r.intent || null,
    budget_band: r.budget_band || null,
    urgency: r.urgency || null,
    crm_record_id: row.crm_record_id || null,
    attempts: row.attempts,
  };
};
const limit = Math.min(Math.max(Number(args.limit) || 20, 1), 50);
const out = (result, extra = {}) => [{ json: { result: JSON.stringify(result), ...extra } }];

switch (args.tool) {
  case 'search_leads': {
    const q = String(args.query || '').toLowerCase().trim();
    const status = String(args.status || '').trim();
    const found = leads
      .map(view)
      .filter((l) => !status || l.status === status)
      .filter((l) => !q || [l.name, l.company, l.intent, l.lead_key].join(' ').toLowerCase().includes(q))
      .reverse()
      .slice(0, limit);
    return out({ count: found.length, leads: found });
  }
  case 'get_lead_status': {
    const row = [...leads].reverse().find((r) => r.lead_key === args.lead_key);
    if (!row) return out({ error: `no lead with lead_key ${args.lead_key}` });
    return out({
      lead: view(row),
      last_error: row.last_error || null,
      dead_letters: dlq.filter((d) => d.lead_key === args.lead_key)
        .map(({ stage, reason, status, attempts, createdAt }) => ({ stage, reason, status, attempts, created_at: createdAt })),
      approvals: approvals.filter((a) => a.lead_key === args.lead_key)
        .map(({ kind, status, channel, requested_at, responded_at, reviewer, reason }) =>
          ({ kind, status, channel, requested_at, responded_at, reviewer, reason })),
    });
  }
  case 'list_dead_letters': {
    const status = String(args.status || 'open');
    const entries = dlq.filter((d) => status === 'all' || d.status === status).reverse().slice(0, limit)
      .map(({ lead_key, stage, reason, status: s, attempts, createdAt }) =>
        ({ lead_key, stage, reason: String(reason).slice(0, 300), status: s, attempts, created_at: createdAt }));
    return out({ count: entries.length, dead_letters: entries });
  }
  case 'replay_dead_letter': {
    const entry = dlq.find((d) => d.lead_key === args.lead_key && d.status === 'open');
    if (!entry) return out({ error: `no open dead letter for lead_key ${args.lead_key}` });
    const pending = approvals.find((a) => a.lead_key === args.lead_key && a.kind === 'replay' && a.status === 'pending');
    if (pending) return out({ status: 'pending_approval', message: 'A replay request for this lead is already waiting for approval.' });
    return out(
      {
        status: 'pending_approval',
        message: 'Replay requested. A human must approve it before anything is written.',
      },
      {
        request_approval: true,
        approval: {
          kind: 'replay',
          lead_key: args.lead_key,
          title: `Replay dead letter (${entry.stage})`,
          details: { stage: entry.stage, reason: String(entry.reason).slice(0, 300), requested_reason: args.reason || '' },
        },
      },
    );
  }
  default:
    return out({ error: `unknown tool ${args.tool}` });
}
