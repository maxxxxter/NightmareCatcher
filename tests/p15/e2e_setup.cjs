// Browser-Test und Bilder für P15: Assistent beim ersten Start, Hinweise, Einstellungen.
//   node tests/p15/e2e_setup.cjs <base-url> <session> <bild-ordner|-> [theme]
const { chromium } = require('playwright');
const [base, sessionSecret, outDir = '-', theme = 'unifi'] = process.argv.slice(2);
const shot = async (page, name) => { if (outDir !== '-') await page.screenshot({ path: `${outDir}/${name}.png` }); };
const assert = (cond, msg) => { if (!cond) { console.error('FEHLER:', msg); process.exitCode = 1; } else console.log('ok:', msg); };

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: outDir === '-' ? 1 : 2 });
  const u = new URL(base);
  await ctx.addCookies([{ name: 'nc_session', value: sessionSecret, domain: u.hostname, path: '/' }]);
  await ctx.addInitScript((t) => { try { localStorage.setItem('nc-theme', t); } catch (e) {} }, theme);
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });

  await page.goto(base + '/#/overview');
  await page.waitForSelector('.setup', { timeout: 8000 });
  assert(await page.isVisible('.setup'), 'Assistent erscheint beim ersten Start');
  await page.waitForTimeout(300);
  await shot(page, `1-assistent-stufe-${theme}`);

  // Heimnetz-Server ansehen, dann zurück zu „Nur dieser PC“
  await page.click('.setup-choice:has-text("Heimnetz-Server")');
  assert((await page.locator('.setup__step').count()) === 4, 'Heimnetz-Server hat 4 Schritte');
  await shot(page, `2-assistent-server-${theme}`);
  await page.click('.setup-choice:has-text("Nur dieser PC")');
  assert((await page.locator('.setup__step').count()) === 3, 'Nur dieser PC hat 3 Schritte');
  await page.click('.setup__foot >> text=Weiter');
  await page.fill('input[placeholder="https://192.168.1.1"]', 'https://192.168.1.1');
  await shot(page, `3-assistent-unifi-${theme}`);
  await page.click('.setup__foot >> text=Weiter');
  await page.waitForSelector('.setup-summary');
  assert(await page.isVisible('.setup-mode'), 'Fenster/Browser-Wahl sichtbar (Desktop-Programm)');
  await page.click('.setup-mode:has-text("Browser")');
  await shot(page, `4-assistent-fertig-${theme}`);
  await page.click('.setup__foot >> text=Einrichtung abschließen');
  await page.waitForSelector('.setup', { state: 'detached', timeout: 8000 });
  const st = await page.evaluate(() => fetch('/api/v2/meta/capabilities', { credentials: 'same-origin' }).then(r => r.json()));
  assert(st.setup.completed === true && st.setup.choice === 'local', 'Zustand gespeichert (local)');
  assert(st.ui.open_mode === 'browser', 'ui_open_mode gespeichert');
  const settings = await page.evaluate(() => fetch('/api/v2/admin/settings', { credentials: 'same-origin' }).then(r => r.json()));
  assert(settings.unifi_controller_url === 'https://192.168.1.1', 'UniFi-Adresse gespeichert');
  assert(settings.server_module_enabled === false, 'Stufe bleibt lokal');

  // Hinweise
  await page.waitForSelector('#stage-hints .server-hint');
  assert((await page.textContent('#stage-hints')).includes('Volle Funktion mit Server-Modul'), 'Hinweis auf der Übersicht');
  assert((await page.textContent('#status-stage')) === 'Nur dieser PC', 'Stufe in der Statusleiste');
  await page.waitForTimeout(500);
  await shot(page, `5-uebersicht-hinweis-${theme}`);
  await page.goto(base + '/#/network');
  await page.waitForSelector('#stage-hints .server-hint');
  assert((await page.textContent('#stage-hints')).includes('Tachos'), 'Hinweis auf der Seite Netz');
  await page.click('#stage-hints .server-hint__close');
  assert(await page.isHidden('#stage-hints'), 'Hinweis lässt sich ausblenden');

  // Einstellungen: Karte Server-Modul und Hinweise an Karten
  await page.goto(base + '/#/settings/server');
  await page.waitForSelector('.pg-settings-stage .chip');
  assert((await page.textContent('.pg-settings-stage')).includes('nur mit Server-Modul'), 'Überblick in der Karte Server-Modul');
  assert((await page.locator('.pg-settings .server-hint').count()) >= 3, 'Hinweise an eingeschränkten Karten');
  await page.waitForTimeout(400);
  await page.locator('#pg-settings-server').scrollIntoViewIfNeeded();
  await shot(page, `6-einstellungen-server-modul-${theme}`);

  // Menü: Assistent erneut öffnen, mit Escape schließen
  await page.click('#menu-btn');
  assert(await page.isVisible('text=Einrichtungsassistent …'), 'Menüpunkt Einrichtungsassistent');
  await page.click('text=Einrichtungsassistent …');
  await page.waitForSelector('.setup');
  await page.keyboard.press('Escape');
  await page.waitForSelector('.setup', { state: 'detached' });

  // Handy-Breite
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => fetch('/api/v2/meta/setup', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: '{"completed": false}' }));
  await page.goto(base + '/#/overview'); await page.reload();
  await page.waitForSelector('.setup');
  await page.waitForTimeout(300);
  await shot(page, `7-assistent-handy-${theme}`);

  // Beispieldaten (?demo=1): Assistent speichert nichts (Codex)
  await page.setViewportSize({ width: 1280, height: 860 });
  const before = await page.evaluate(() => fetch('/api/v2/meta/capabilities', { credentials: 'same-origin' }).then(r => r.json()));
  await page.goto(base + '/?demo=1#/overview');
  await page.waitForSelector('#status-stage:has-text("Nur dieser PC")');
  await page.click('#menu-btn');
  await page.click('text=Einrichtungsassistent …');
  await page.waitForSelector('.setup');
  assert((await page.textContent('.setup__msg')).includes('Beispieldaten'), 'Demo-Hinweis im Assistenten');
  await page.click('.setup-choice:has-text("Heimnetz-Server")');
  for (let i = 0; i < 3; i++) await page.click('.setup__foot >> text=Weiter');
  await page.click('.setup__foot >> text=Einrichtung abschließen');
  await page.waitForSelector('.setup', { state: 'detached' });
  const after = await page.evaluate(() => fetch('/api/v2/meta/capabilities', { credentials: 'same-origin' }).then(r => r.json()));
  assert(after.stage === 'local' && JSON.stringify(after.setup) === JSON.stringify(before.setup), 'Demo speichert nichts');

  assert(errors.length === 0, `keine Skriptfehler (${errors.join(' | ')})`);
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
