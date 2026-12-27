// Screenshots der wichtigsten Seiten mit echten Daten aus der Gesamtprobe.
//   node tests/e2e/screenshots.cjs <basis-url> <zielordner> [<störungs-id>] [<client-mac>]
// Theme „UniFi“ (Standard), deviceScaleFactor 2. Zählt Konsolenfehler und Seitenfehler
// und gibt am Ende „Konsolenfehler: <n>“ aus (die Gesamtprobe erwartet 0).
const { chromium } = require('playwright');
const path = require('path');

const BASE = process.argv[2];
const OUT = process.argv[3];
const INCIDENT = process.argv[4] || '';
const MAC = process.argv[5] || '';
const SESSION = process.env.NC_SESSION || '';   // lokales Sitzungs-Token (P11)

const SHOTS = [
  { file: '01-uebersicht.png', hash: '#/overview', wait: '.pg-overview' },
  { file: '02-stoerungen.png', hash: '#/incidents?range=1h', wait: '[class*="pg-incidents"]' },
  ...(INCIDENT ? [{ file: '03-stoerung-detail.png', hash: `#/incidents/${INCIDENT}`, wait: '[class*="pg-incidents"]' }] : []),
  { file: '04-netz.png', hash: '#/network', wait: '[class*="pg-network"]' },
  { file: '05-geraete.png', hash: '#/devices', wait: '[class*="pg-devices"]' },
  ...(MAC ? [{ file: '06-geraet-detail.png', hash: `#/devices/${encodeURIComponent(MAC)}?range=1h`, wait: '[class*="pg-devices"]' }] : []),
  { file: '07-muster.png', hash: '#/patterns?range=24h', wait: '[class*="pg-patterns"]' },
  { file: '08-einstellungen.png', hash: '#/settings', wait: '.pg-settings-section' },
];

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  let failed = 0;
  async function newPage(viewport) {
    const ctx = await browser.newContext({ viewport, deviceScaleFactor: 2, colorScheme: 'dark' });
    await ctx.addInitScript(() => { try { localStorage.setItem('nc-theme', 'unifi'); } catch (e) { /* */ } });
    if (SESSION) await ctx.addCookies([{ name: 'nc_session', value: SESSION, url: BASE }]);
    const page = await ctx.newPage();
    page.on('console', (m) => { if (m.type() === 'error') problems.push(`[console] ${page.url()}: ${m.text()}`); });
    page.on('pageerror', (e) => problems.push(`[pageerror] ${page.url()}: ${e.message}`));
    page.on('requestfailed', (r) => problems.push(`[requestfailed] ${r.url()}: ${r.failure() && r.failure().errorText}`));
    return { ctx, page };
  }
  async function shoot(page, s) {
    await page.goto(`${BASE}/${s.hash}`, { waitUntil: 'networkidle' });
    try {
      await page.waitForSelector(s.wait, { timeout: 10000 });
    } catch (e) {
      failed++;
      problems.push(`[fehlt] ${s.hash}: ${s.wait} nicht gefunden`);
    }
    await page.waitForTimeout(1500);            // Diagramme/Poller zeichnen lassen
    await page.screenshot({ path: path.join(OUT, s.file), fullPage: true });
    console.log(`Screenshot ${s.file}`);
  }
  try {
    const { ctx, page } = await newPage({ width: 1440, height: 900 });
    for (const s of SHOTS) await shoot(page, s);
    await ctx.close();
    const mobile = await newPage({ width: 390, height: 844 });
    await shoot(mobile.page, { file: '09-uebersicht-handy.png', hash: '#/overview', wait: '.pg-overview' });
    await mobile.ctx.close();
  } finally {
    await browser.close();
  }
  for (const p of problems) console.log(p);
  console.log(`Konsolenfehler: ${problems.length}`);
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
