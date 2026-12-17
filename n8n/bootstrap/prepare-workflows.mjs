// Copy the repo workflows into the n8n data volume and apply deployment-time switches.
// Usage: node prepare-workflows.mjs <src-dir> <dest-dir>
//
// SHEETS_AUTH=google_service_account switches the Google Sheets adapter's HTTP nodes from the
// generic Bearer credential (used by the mock and for short-lived tokens) to n8n's
// "Google Service Account API" credential, which mints and refreshes access tokens itself.
import fs from 'node:fs';
import path from 'node:path';

const [src, dest] = process.argv.slice(2);
fs.rmSync(dest, { recursive: true, force: true });
fs.mkdirSync(dest, { recursive: true });

const sheetsAuth = process.env.SHEETS_AUTH || 'bearer';
if (!['bearer', 'google_service_account'].includes(sheetsAuth)) {
  console.error(`[raiin] SHEETS_AUTH must be bearer or google_service_account, got ${sheetsAuth}`);
  process.exit(1);
}

for (const file of fs.readdirSync(src).filter((f) => f.endsWith('.json'))) {
  const wf = JSON.parse(fs.readFileSync(path.join(src, file), 'utf8'));
  if (file === 'sheets.json' && sheetsAuth === 'google_service_account') {
    for (const node of wf.nodes) {
      if (node.type !== 'n8n-nodes-base.httpRequest') continue;
      node.parameters.authentication = 'predefinedCredentialType';
      node.parameters.nodeCredentialType = 'googleApi';
      delete node.parameters.genericAuthType;
      node.credentials = { googleApi: { id: 'raiinGoogleSa001', name: 'Google service account' } };
    }
    console.log('[raiin] Google Sheets adapter uses the Google service account credential');
  }
  fs.writeFileSync(path.join(dest, file), JSON.stringify(wf));
}
