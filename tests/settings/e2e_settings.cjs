// E2E-Test der Einstellungen-Seite (P8) im echten Browser.
//   node tests/settings/e2e_settings.cjs <basis-url>
// Wird von test_settings_page.py gestartet (übersprungen ohne node/playwright).
const { chromium } = require('playwright');
const assert = require('assert');

const BASE = process.argv[2] || 'http://127.0.0.1:8765';
const SESSION = process.argv[3] || '';   // lokales Sitzungs-Token (P11), von _serve.py

async function json(url, opts = {}) {
  const headers = { ...(opts.headers || {}), ...(SESSION ? { 'X-NC-Session': SESSION } : {}) };
  const r = await fetch(BASE + url, { ...opts, headers }); return { status: r.status, body: await r.json().catch(() => null) }; }

(async () => {
  const browser = await chromium.launch();
  const errors = [];
  try {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    if (SESSION) await ctx.addCookies([{ name: 'nc_session', value: SESSION, url: BASE }]);
    const page = await ctx.newPage();
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(`${BASE}/#/settings`);
    await page.waitForSelector('.pg-settings-section');

    // Alle Schema-Schlüssel haben ein Feld
    const schema = (await json('/api/v2/admin/settings/schema')).body;
    for (const s of schema.settings) {
      assert(await page.$(`[data-key="${s.key}"]`), `Feld fehlt: ${s.key}`);
    }

    // Schwellwert: kritisch unter Warnung → Fehler, Speichern gesperrt
    await page.click('details[data-group="agents"] > summary');
    const crit = page.locator('[data-key="loss_percent_crit"] input');
    await crit.fill('0,5');
    await page.waitForSelector('[data-key="loss_percent_crit"] .pg-settings-field__error:not([hidden])');
    assert(await page.locator('.pg-settings-bar .btn--primary').isDisabled(), 'Speichern trotz Fehler aktiv');

    // Korrigieren, LAN-Schwellwert und Schalter ändern, speichern
    await crit.fill('12,5');
    await page.click('details[data-group="lan"] > summary');
    await page.locator('[data-key="lan_util_warn_pct"] input').fill('60');
    await page.locator('[data-key="monitor_lan_throughput"] input').uncheck();
    await page.locator('[data-key="unifi_api_key"] input').fill('geheim-123');
    const barText = await page.locator('.pg-settings-bar__text').textContent();
    assert(/4 Änderungen/.test(barText), barText);
    await page.click('.pg-settings-bar .btn--primary');
    await page.waitForSelector('.pg-settings-toast--ok:not([hidden])');
    const saved = (await json('/api/v2/admin/settings')).body;
    assert.strictEqual(saved.loss_percent_crit, 12.5);
    assert.strictEqual(saved.lan_util_warn_pct, 60);
    assert.strictEqual(saved.monitor_lan_throughput, false);
    assert.strictEqual(saved.unifi_api_key, true);

    // Etage zuordnen
    const sel = page.locator('select[aria-label="Etage für AP 1.OG"]');
    await sel.selectOption('1.OG');
    await page.click('.pg-settings-bar .btn--primary');
    await page.waitForSelector('.pg-settings-toast--ok:not([hidden])');
    const devs = (await json('/api/v2/unifi/devices')).body;
    assert.strictEqual(devs.find(d => d.device_name === 'AP 1.OG').floor, '1.OG');

    // Geräte-Wächter: Zeile ohne Adresse ist ein Fehler
    await page.click('[data-key="watch_targets"] button:has-text("Gerät hinzufügen")');
    await page.waitForSelector('[data-key="watch_targets"] .pg-settings-field__error:not([hidden])');
    await page.locator('[data-key="watch_targets"] input[aria-label="Adresse Zeile 1"]').fill('192.168.1.60');
    await page.locator('[data-key="watch_targets"] input[aria-label="Port Zeile 1"]').fill('554');
    await page.click('.pg-settings-bar .btn--primary');
    await page.waitForSelector('.pg-settings-toast--ok:not([hidden])');
    const s2 = (await json('/api/v2/admin/settings')).body;
    assert.deepStrictEqual(s2.watch_targets, [{ name: '', host: '192.168.1.60', port: 554 }]);

    // Farbschema: sofort sichtbar, mit Speichern auf dem Server
    await page.click('.pg-settings-theme__tile:has-text("Radler Labs")');
    assert.strictEqual(await page.evaluate(() => document.documentElement.dataset.theme), 'radler');
    await page.click('.pg-settings-bar .btn--primary');
    await page.waitForSelector('.pg-settings-toast--ok:not([hidden])');
    assert.strictEqual((await json('/api/v2/admin/settings')).body.theme, 'radler');

    // Entwurf bleibt beim Seitenwechsel erhalten
    await page.locator('[data-key="ping_target_internet"] input').fill('9.9.9.9');
    await page.click('a[data-page="overview"]');
    await page.waitForTimeout(300);
    await page.click('a[data-page="settings"]');
    await page.waitForSelector('.pg-settings-section');
    assert.strictEqual(await page.locator('[data-key="ping_target_internet"] input').inputValue(), '9.9.9.9');
    await page.click('.pg-settings-bar button:has-text("Verwerfen")');
    assert.strictEqual(await page.locator('[data-key="ping_target_internet"] input').inputValue(), '1.1.1.1');

    // Testversand eines Kanals (P5-Endpunkt): ntfy ohne Thema ist nicht eingerichtet
    await page.locator('[data-key="notify_ntfy_enabled"] input').check();
    await page.click('fieldset:has-text("ntfy") button:has-text("Test senden")');
    await page.waitForSelector('text=nicht vollständig eingerichtet');
    await page.click('.pg-settings-bar button:has-text("Verwerfen")');

    // Alte Adresse /settings führt zur neuen Seite
    await page.goto(`${BASE}/settings`);
    await page.waitForSelector('.pg-settings-section');

    // Von einem anderen Gerät (Proxy-Header = nicht lokal): erst gesperrt, mit Passwort offen
    const remote = await browser.newPage({ extraHTTPHeaders: { 'X-Forwarded-For': '192.168.1.77' } });
    remote.on('pageerror', e => errors.push(e.message));
    await remote.goto(`${BASE}/#/settings`);
    await remote.waitForSelector('text=Noch kein Admin-Passwort vergeben');
    await page.goto(`${BASE}/#/settings/sicherheit`);
    await page.waitForSelector('.pg-settings-section');
    const pw = page.locator('#pg-settings-sicherheit input[type="password"][autocomplete="new-password"]');
    await pw.nth(1).fill('geheim77');   // nth(0) ist das Agent-Token
    await pw.nth(2).fill('geheim77');
    await page.click('button:has-text("Passwort vergeben")');
    await page.waitForSelector('text=Admin-Passwort gespeichert.');
    await remote.reload();
    await remote.waitForSelector('#pg-settings-login');
    await remote.fill('#pg-settings-login', 'falsch');
    await remote.click('button:has-text("Anmelden")');
    await remote.waitForSelector('text=Das Passwort stimmt nicht.');
    await remote.fill('#pg-settings-login', 'geheim77');
    await remote.click('button:has-text("Anmelden")');
    await remote.waitForSelector('.pg-settings-section');
    assert(errors.length === 0, errors.join('\n'));
    console.log('E2E OK');
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
