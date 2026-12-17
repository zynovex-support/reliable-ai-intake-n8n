// Create the data tables through the ops/setup webhook (idempotent). Retries while the
// freshly started n8n registers its webhooks.
const port = process.env.N8N_PORT || '5678';
const url = `http://127.0.0.1:${port}/webhook/ops/setup`;

for (let attempt = 1; attempt <= 30; attempt++) {
  try {
    const res = await fetch(url, { method: 'POST', headers: { 'X-API-Key': process.env.INTAKE_API_KEY } });
    if (res.ok) {
      console.log(`[raiin] data tables ready: ${await res.text()}`);
      process.exit(0);
    }
    if (res.status !== 404 || attempt % 10 === 0) console.log(`[raiin] setup webhook answered ${res.status}, retrying`);
  } catch (error) {
    console.log(`[raiin] setup webhook not reachable yet (${error.cause?.code || error.message})`);
  }
  await new Promise((r) => setTimeout(r, 1000));
}
console.error('[raiin] could not create data tables');
process.exit(1);
