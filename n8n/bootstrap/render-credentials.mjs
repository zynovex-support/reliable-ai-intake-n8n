// Render the n8n credentials import file from environment variables (printed to stdout).
// The output contains secrets: the entrypoint writes it with umask 077 and deletes it after import.
const env = process.env;

function required(name) {
  const value = env[name];
  if (!value) {
    console.error(`[raiin] missing required environment variable ${name}`);
    process.exit(1);
  }
  return value;
}

const bearer = (id, name, token) => ({ id, name, type: 'httpBearerAuth', data: { token } });

const credentials = [
  {
    id: 'raiinIntakeKey01',
    name: 'Intake API key',
    type: 'httpHeaderAuth',
    data: { name: 'X-API-Key', value: required('INTAKE_API_KEY') },
  },
  bearer('raiinLlmPrimary1', 'LLM primary API key', required('LLM_PRIMARY_API_KEY')),
  bearer('raiinLlmFallbck1', 'LLM fallback API key', env.LLM_FALLBACK_API_KEY || required('LLM_PRIMARY_API_KEY')),
  // Placeholders keep the adapters importable when that CRM is not used.
  bearer('raiinSheetsTok01', 'Google Sheets access token', env.SHEETS_ACCESS_TOKEN || 'not-configured'),
  bearer('raiinHubspotTok1', 'HubSpot private app token', env.HUBSPOT_ACCESS_TOKEN || 'not-configured'),
];

if (env.SHEETS_AUTH === 'google_service_account') {
  credentials.push({
    id: 'raiinGoogleSa001',
    name: 'Google service account',
    type: 'googleApi',
    data: {
      region: 'global',
      email: required('GOOGLE_SA_EMAIL'),
      // .env files usually hold the PEM key on one line with literal \n sequences.
      privateKey: required('GOOGLE_SA_PRIVATE_KEY').replace(/\\n/g, '\n'),
      inpersonate: false,
      httpNode: true,
      scopes: 'https://www.googleapis.com/auth/spreadsheets',
    },
  });
}

process.stdout.write(JSON.stringify(credentials));
