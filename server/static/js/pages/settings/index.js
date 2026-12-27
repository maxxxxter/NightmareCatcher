// Seite „Einstellungen“ (Paket P8, Funktion F15).
//
// Baut sich aus dem Settings-Schema des Servers (GET /api/v2/admin/settings/schema):
// Grundeinstellungen sind sichtbar, Schwellwerte stehen je Karte unter „Erweitert“.
// Gespeichert wird gesammelt über die Leiste unten (PUT /api/v2/admin/settings, nur
// geänderte Schlüssel). Etagen, Admin-Passwort, Autostart und Sicherung nutzen die
// übrigen Admin-Endpunkte aus docs/api-v2.md.
//
// Die Seite pollt nicht: Werte werden beim Betreten geladen, damit der zentrale Takt
// keine Eingaben überschreibt. Ein ungespeicherter Entwurf bleibt beim Seitenwechsel
// erhalten (nur in diesem Tab).
import { h, replace } from '../../core/dom.js';
import { pageHeader } from '../../core/page.js';
import { previewTheme, applyServerUi } from '../../core/theme.js';
import { api } from '../../core/api.js';
import { createCard, createChip, createEmpty, createGauge } from '../../components/index.js';
import { admin, getPassword, setPassword } from './admin-api.js';
import { createForm, pairLabel } from './form.js';
import { createField, createWatchEditor } from './fields.js';
import { SECTIONS, PLACEMENT, SUBGROUPS, CARD_TEXT } from './layout.js';
import { createRoleCard } from './role-card.js';
import { stageHint, stagePanel } from './stage.js';
import { refreshCapabilities } from '../../core/capabilities.js';
import { createFloorsCard, createPasswordCard, createProgramCard, createBackupCard, createLoopsCard, createThemePicker } from './cards.js';
import { createPairingCard } from './pairing-card.js';

const CSS_ID = 'pg-settings-css';
let keptDraft = null;          // Entwurf über Seitenwechsel hinweg
let root = null;
let teardown = [];
let target = null;             // Abschnitt aus der Adresse (#/settings/<abschnitt>)

function runTeardown() {
  for (const fn of teardown) { try { fn(); } catch (e) { console.error(e); } }
  teardown = [];
}

/** Zum Abschnitt springen (id aus SECTIONS, z. B. „benachrichtigung“); true, wenn gefunden. */
function scrollToSection(id, smooth = false) {
  if (!id || !root) return false;
  const t = document.getElementById(`pg-settings-${id}`);
  if (!t || !root.contains(t)) return false;
  t.scrollIntoView({ behavior: smooth ? 'smooth' : 'auto', block: 'start' });
  t.focus({ preventScroll: true });
  return true;
}

function ensureCss() {
  if (document.getElementById(CSS_ID)) return;
  document.head.append(h('link', { id: CSS_ID, rel: 'stylesheet', href: new URL('./settings.css', import.meta.url).href }));
}

export default {
  title: 'Einstellungen',
  ranges: false,
  sources: () => ({}),
  mount(el, ctx) {
    ensureCss();
    root = h('div', { class: 'pg-settings' });
    el.append(root);
    target = (ctx.route.params && ctx.route.params[0]) || null;
    start(ctx);
  },
  update() {},
  // Adresse innerhalb der Seite geändert (#/settings/<abschnitt>): hinscrollen, nicht neu aufbauen.
  route(ctx) {
    target = (ctx.route.params && ctx.route.params[0]) || null;
    scrollToSection(target, true);
  },
  unmount() {
    previewTheme(null);  // ungespeicherte Vorschau verwerfen
    runTeardown();       // sichert dabei einen ungespeicherten Entwurf in keptDraft
    root = null;
  },
};

// ---------------------------------------------------------------------------
// Start: Zugang prüfen, Schema und Werte laden

/**
 * (Neu-)Aufbau: erst den alten Aufbau abbauen (Listener, Observer; ungespeicherter
 * Entwurf wird dabei in keptDraft gesichert und von build() wiederhergestellt).
 * discardDraft: Entwurf bewusst verwerfen (z. B. nach dem Import einer Sicherung).
 */
async function start(ctx, { discardDraft = false } = {}) {
  runTeardown();
  if (discardDraft) keptDraft = null;
  const mine = root;
  replace(mine, pageHeader('Einstellungen', 'Wird geladen …'));
  let status = null;
  try { status = await admin.get('/api/v2/admin/status'); } catch { /* alter Server oder offline */ }
  let schema; let values;
  try {
    [schema, values] = await Promise.all([admin.get('/api/v2/admin/settings/schema'), admin.get('/api/v2/admin/settings')]);
  } catch (e) {
    if (root !== mine) return;
    if (e.status === 401 || e.status === 429) return showLogin(ctx, e);
    if (e.status === 403) return showNoPassword(status);
    return showError(ctx, e);
  }
  if (root !== mine) return;
  build(ctx, schema, values, status);
}

function showLogin(ctx, e) {
  const input = h('input', { type: 'password', id: 'pg-settings-login', class: 'pg-settings-input', autocomplete: 'current-password', required: true });
  const msg = h('p', { class: 'pg-settings-field__error', role: 'alert', hidden: true });
  if (e && e.status === 429) { msg.textContent = `Zu viele Fehlversuche. Bitte ${e.retryAfter ? `${Math.ceil(e.retryAfter / 60)} min` : 'einige Minuten'} warten.`; msg.hidden = false; }
  else if (getPassword()) { msg.textContent = 'Das Passwort stimmt nicht.'; msg.hidden = false; setPassword(''); }
  const form = h('form', { class: 'pg-settings-login', onsubmit: (ev) => { ev.preventDefault(); setPassword(input.value); start(ctx); } },
    h('label', { for: 'pg-settings-login', class: 'pg-settings-field__label' }, 'Admin-Passwort'),
    h('div', { class: 'row' }, input, h('button', { type: 'submit', class: 'btn btn--primary' }, 'Anmelden')),
    msg);
  const card = createCard({
    title: 'Anmeldung nötig', status: { level: 'warning', label: 'geschützt' },
    body: [h('p', null, 'Du öffnest die Einstellungen von einem anderen Gerät. Bitte gib das Admin-Passwort ein, das am Server-PC vergeben wurde.'), form],
    footer: 'Das Passwort bleibt nur in diesem Browser-Tab gespeichert.',
  });
  replace(root, pageHeader('Einstellungen', 'Zugang geschützt'), h('div', { class: 'pg-settings-narrow' }, card.el));
  input.focus();
}

function showNoPassword(status) {
  const card = createCard({
    title: 'Nur am Server-PC änderbar', status: { level: 'info', label: 'kein Passwort' },
    body: createEmpty({ icon: 'offline', title: 'Noch kein Admin-Passwort vergeben',
      text: 'Ohne Admin-Passwort lassen sich die Einstellungen nur direkt am PC ändern, auf dem der Server läuft (http://localhost:8765/#/settings). Vergib dort unter „Sicherheit“ ein Passwort, dann geht es auch von diesem Gerät.' }).el,
    footer: status && status.agent_token_set ? 'Agent-Token ist gesetzt.' : null,
  });
  replace(root, pageHeader('Einstellungen', 'Zugang geschützt'), h('div', { class: 'pg-settings-narrow' }, card.el));
}

function showError(ctx, e) {
  const card = createCard({
    title: 'Einstellungen nicht geladen', status: { level: 'error', label: 'Fehler' },
    body: createEmpty({ icon: 'error', title: e.status === 0 ? 'Server nicht erreichbar' : `Fehler vom Server (${e.status})`, text: e.message,
      action: { label: 'Erneut versuchen', onClick: () => start(ctx) } }).el,
  });
  replace(root, pageHeader('Einstellungen', ''), h('div', { class: 'pg-settings-narrow' }, card.el));
}

// ---------------------------------------------------------------------------
// Aufbau

function build(ctx, schema, values, status) {
  const fields = [];
  let ready = false;
  const form = createForm(schema, { onChange: () => { if (ready) refresh(); } });
  form.load(values);
  form.restore(keptDraft);
  const extras = [];       // weitere Karten mit eigenem Entwurf (Etagen)

  const byGroup = new Map();
  for (const s of schema.settings) {
    const g = PLACEMENT[s.key] || s.group;
    if (!byGroup.has(g)) byGroup.set(g, []);
    byGroup.get(g).push(s);
  }
  const usedGroups = new Set(SECTIONS.flatMap(s => s.cards));
  const rest = [...byGroup.keys()].filter(g => !usedGroups.has(g));
  const sections = rest.length ? [...SECTIONS, { id: 'weitere', title: 'Weitere', cards: rest }] : SECTIONS;

  // ---- Abschnitts-Navigation
  const tabs = h('nav', { class: 'pg-settings-tabs', 'aria-label': 'Abschnitte der Einstellungen' },
    sections.map(sec => h('a', { href: `#/settings/${sec.id}`, class: 'pg-settings-tab', dataset: { target: sec.id },
      onclick: (e) => { e.preventDefault(); scrollToSection(sec.id, true); } }, sec.title)));

  // ---- Karten
  const cardFor = (group) => {
    if (group === ':password') return createPasswordCard({ admin, status, onPasswordChanged: () => {} });
    if (group === ':floors') { const c = createFloorsCard({ admin, onChange: () => { if (ready) refresh(); } }); extras.push(c); return c; }
    if (group === ':program') return createProgramCard({ admin });
    if (group === ':backup') return createBackupCard({ admin, form, onImported: () => start(ctx, { discardDraft: true }) });
    if (group === ':loops') return createLoopsCard({ admin });
    if (group === ':role') { const c = createRoleCard({ admin }); teardown.push(() => c.dispose()); return c; }
    if (group === ':pairing') { const c = createPairingCard({ admin }); teardown.push(() => c.destroy()); return c; }
    const specs = byGroup.get(group);
    if (!specs || !specs.length) return null;
    return settingsCard(group, specs);
  };

  function settingsCard(group, specs) {
    const title = schema.groups[group] || group;
    const basic = specs.filter(s => !s.advanced);
    const adv = specs.filter(s => s.advanced);
    const body = [];
    if (CARD_TEXT[group]) body.push(h('p', { class: 'muted pg-settings-card__text' }, CARD_TEXT[group]));
    // P15: Ausbaustufe – Hinweis statt Sperre, Überblick in der Karte „Server-Modul“
    const stageEl = group === 'server' ? stagePanel({ onWizardDone: () => start(ctx, { discardDraft: true }) }) : stageHint(group);
    if (stageEl) { body.push(stageEl.el); teardown.push(stageEl.destroy); }
    if (group === 'general' && form.specs.get('theme')) { const tp = createThemePicker({ form, spec: form.specs.get('theme') }); fields.push(tp); body.push(tp.el); }

    const subs = SUBGROUPS[group] || [];
    const inSub = (s) => subs.find(sg => s.key.startsWith(sg.prefix));
    const plain = basic.filter(s => !inSub(s) && !(group === 'general' && s.key === 'theme'));
    if (plain.length) body.push(fieldGrid(plain));
    for (const sg of subs) {
      const sSpecs = basic.filter(s => s.key.startsWith(sg.prefix));
      if (!sSpecs.length) continue;
      body.push(subgroup(sg, sSpecs));
    }
    const actions = [];
    if (group === 'unifi') body.push(testRow('Verbindung testen', '/api/v2/admin/test/unifi', () => pick(['unifi_controller_url', 'unifi_username', 'unifi_password', 'unifi_api_key', 'unifi_site', 'unifi_verify_ssl']), 'Prüft den Login (Nutzer und Passwort) und, falls gesetzt, den API-Key getrennt (höchstens alle 30 s).'));
    if (group === 'mail') body.push(testRow('Test-Mail senden', '/api/v2/admin/test/mail', () => pick([...form.specs.keys()].filter(k => k.startsWith('mail_'))), 'Schickt eine Test-Mail mit den eingegebenen Werten.'));
    if (group === 'mqtt') body.push(testRow('Zustand jetzt senden', '/api/v2/notify/mqtt/publish', () => pick([...form.specs.keys()].filter(k => k.startsWith('mqtt_'))), 'Schickt den aktuellen Zustand und die Home-Assistant-Discovery sofort an den Broker.'));
    if (group === 'bridge') body.push(bridgeInfo());
    if (group === 'security') body.push(tokenTools());
    if (group === 'lan') body.push(lanPreview());

    if (adv.length) body.push(advanced(adv, group));
    const card = createCard({ title, body, status: null, actions });
    card.el.dataset.group = group;
    const enabledKey = specs.find(s => /_enabled$/.test(s.key) && !s.advanced && !inSub(s));
    const syncChip = () => {
      if (!enabledKey) return;
      const on = !!form.value(enabledKey.key);
      card.update({ status: { level: on ? 'ok' : 'unknown', label: on ? 'aktiv' : 'aus' } });
    };
    fields.push({ sync: syncChip });
    return card;
  }

  function pick(keys) {
    const out = {};
    for (const k of keys) { const v = form.value(k); if (v !== '' && v !== null && v !== undefined) out[k] = v; }
    return out;
  }

  function fieldGrid(specs, opts = {}) {
    const bools = specs.filter(s => s.type === 'bool');
    const rest = specs.filter(s => s.type !== 'bool');
    if (bools.length && rest.length) return h('div', null, fieldGrid(bools, opts), fieldGrid(rest, opts));
    return h('div', { class: 'pg-settings-grid' }, specs.map(s => {
      const f = s.type === 'list' && s.key === 'watch_targets' ? createWatchEditor(s, form) : createField(s, form, opts);
      fields.push(f);
      return f.el;
    }));
  }

  function subgroup(sg, specs) {
    const toggle = specs.find(s => s.key.endsWith('_enabled'));
    const others = specs.filter(s => s !== toggle);
    const inner = h('div', { class: 'pg-settings-sub__fields' }, fieldGrid(others));
    const testBtn = sg.prefix.startsWith('notify_') ? notifyTest(sg) : null;
    const box = h('fieldset', { class: 'pg-settings-sub' },
      h('legend', { class: 'pg-settings-sub__title' }, sg.title),
      h('p', { class: 'muted pg-settings-sub__text' }, sg.text),
      toggle ? fieldGrid([toggle]) : null, inner, testBtn);
    if (toggle) fields.push({ sync: () => { inner.hidden = !form.value(toggle.key); if (testBtn) testBtn.hidden = inner.hidden; } });
    return box;
  }

  function advanced(specs, group) {
    const pairs = form.pairs.filter(p => specs.includes(p.warn));
    const paired = new Set(pairs.flatMap(p => [p.warn.key, p.crit.key]));
    const single = specs.filter(s => !paired.has(s.key));
    const count = h('span', { class: 'pg-settings-adv__count muted' });
    const det = h('details', { class: 'pg-settings-adv', dataset: { group } },
      h('summary', null, 'Erweitert', count),
      pairs.length ? thresholdTable(pairs) : null,
      single.length ? fieldGrid(single, { compact: true }) : null);
    fields.push({ sync: () => {
      const n = specs.filter(s => form.isDirty(s.key)).length;
      const bad = specs.some(s => form.error(s.key));
      count.textContent = ` · ${specs.length} Werte${n ? `, ${n} geändert` : ''}`;
      if (bad && !det.open) det.open = true;
    } });
    return det;
  }

  function thresholdTable(pairs) {
    const rows = pairs.map(p => {
      const w = createField(p.warn, form, { compact: true, label: 'Warnung ab', ariaLabel: p.warn.label });
      const c = createField(p.crit, form, { compact: true, label: 'Kritisch ab', ariaLabel: p.crit.label });
      fields.push(w, c);
      return h('div', { class: 'pg-settings-th__row', role: 'group', 'aria-label': pairLabel(p) },
        h('div', { class: 'pg-settings-th__name' }, pairLabel(p), h('span', { class: 'muted' }, p.higherIsWorse ? '' : ' (kleiner ist schlechter)')),
        h('div', { class: 'pg-settings-th__warn' }, w.el), h('div', { class: 'pg-settings-th__crit' }, c.el));
    });
    return h('div', { class: 'pg-settings-th' },
      h('div', { class: 'pg-settings-th__legend muted', 'aria-hidden': 'true' },
        h('span', { class: 'pg-settings-dot pg-settings-dot--warning' }), 'Warnung', h('span', { class: 'pg-settings-dot pg-settings-dot--error' }), 'Kritisch'),
      rows);
  }

  function testRow(label, url, payload, hint) {
    const result = h('span', { class: 'pg-settings-test__result', role: 'status' });
    const btn = h('button', { type: 'button', class: 'btn', onclick: async () => {
      btn.disabled = true; replace(result, createChip({ level: 'info', label: 'läuft …' }).el);
      try {
        const r = await admin.post(url, payload());
        const parts = [['Login', r.legacy], ['API-Key', r.integration]].filter(([, p]) => p && !p.skipped);
        if (parts.length) {
          replace(result, ...parts.flatMap(([name, p]) => [createChip({ level: p.success ? 'ok' : 'error', label: name }).el, ' ', p.message || '', ' ']));
        } else {
          replace(result, createChip({ level: r.success ? 'ok' : 'error', label: r.success ? 'Erfolg' : 'Fehlgeschlagen' }).el, ' ', r.message || '');
        }
      } catch (e) {
        replace(result, createChip({ level: 'error', label: 'Fehler' }).el, ' ', e.message);
      } finally { btn.disabled = false; }
    } }, label);
    return h('div', { class: 'pg-settings-test' }, btn, result, hint ? h('div', { class: 'muted pg-settings-test__hint' }, hint) : null);
  }

  function notifyTest(sg) {
    const channel = sg.prefix.replace(/^notify_|_$/g, '');
    const result = h('span', { class: 'pg-settings-test__result', role: 'status' });
    const btn = h('button', { type: 'button', class: 'btn', onclick: async () => {
      btn.disabled = true; replace(result, createChip({ level: 'info', label: 'läuft …' }).el);
      try {
        const r = await admin.post('/api/v2/notify/test', { channel, ...pick([...form.specs.keys()].filter(k => k.startsWith(sg.prefix))) });
        replace(result, createChip({ level: r.success ? 'ok' : 'error', label: r.success ? 'Gesendet' : 'Fehlgeschlagen' }).el, ' ', r.message || '');
      } catch (e) {
        const soon = e.status === 404 || e.status === 405 || e.notImplemented;
        replace(result, createChip({ level: soon ? 'info' : 'error', label: soon ? 'noch nicht verfügbar' : 'Fehler' }).el, ' ',
          soon ? 'Der Server kennt den Testversand noch nicht (älterer Stand).' : e.message);
      } finally { btn.disabled = false; }
    } }, 'Test senden');
    return h('div', { class: 'pg-settings-test' }, btn, result);
  }

  function copyable(label, text) {
    const code = h('code', { class: 'pg-settings-copy__text' }, text);
    const btn = h('button', { type: 'button', class: 'btn btn--flat', onclick: async () => {
      try { await navigator.clipboard.writeText(text); btn.textContent = 'Kopiert'; setTimeout(() => { btn.textContent = 'Kopieren'; }, 1500); } catch { /* ohne Zwischenablage */ }
    } }, 'Kopieren');
    return h('div', { class: 'pg-settings-copy' }, h('span', { class: 'muted' }, label), code, btn);
  }

  function bridgeInfo() {
    const origin = location.origin;
    return h('div', { class: 'pg-settings-info' },
      h('h3', null, 'Für die Einrichtung im Speed-Monitor'),
      h('p', { class: 'muted' }, 'Im Speed-Monitor „Metriken im LAN“ einschalten und dort diese Adressen eintragen. Der Webhook braucht das Token von oben.'),
      copyable('Webhook (Speed-Monitor → hier)', `${origin}/api/v2/bridge/webhook`),
      copyable('Heimnetz-Ampel (für den Speed-Monitor)', `${origin}/api/v2/home-health`));
  }

  function tokenTools() {
    const btn = h('button', { type: 'button', class: 'btn', onclick: () => {
      const bytes = new Uint8Array(24); crypto.getRandomValues(bytes);
      const tok = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
      form.set('agent_token', tok);
      const input = root && root.querySelector('[data-key="agent_token"] input');
      if (input) { input.type = 'text'; input.value = tok; }
    } }, 'Zufälliges Token erzeugen');
    return h('div', { class: 'pg-settings-info' },
      h('div', { class: 'row' }, btn),
      h('p', { class: 'muted' }, 'Nach dem Speichern dasselbe Token in jedem Agenten eintragen. Agenten ohne passendes Token werden dann abgewiesen.'));
  }

  function lanPreview() {
    const samples = [[35, 'ruhig'], [78, 'viel Verkehr'], [95, 'Engpass']];
    const wrap = h('div', { class: 'pg-settings-gauges' });
    const gauges = samples.map(([p, text]) => {
      const gg = createGauge({ label: 'Uplink', sublabel: `Beispiel: ${text}`, size: 's' });
      wrap.append(gg.el); return { gg, p };
    });
    const note = h('p', { class: 'muted' });
    fields.push({ sync: () => {
      const w = Number(form.value('lan_util_warn_pct')); const c = Number(form.value('lan_util_crit_pct'));
      const okW = Number.isFinite(w) ? w : 70; const okC = Number.isFinite(c) ? c : 90;
      for (const { gg, p } of gauges) {
        gg.configure({ warnPct: okW, critPct: okC });
        const bps = p / 100 * 1e9;
        gg.update({ utilizationPct: p, rxBps: bps, txBps: bps * 0.2, linkMbps: 1000 });
      }
      const on = form.value('monitor_lan_throughput');
      note.textContent = on ? `So färben sich die Tachos mit den aktuellen Grenzen: ab ${okW} % gelb, ab ${okC} % rot.` : 'Die Tachos sind ausgeschaltet. Es werden keine Durchsatzwerte gesammelt.';
      wrap.classList.toggle('pg-settings-gauges--off', !on);
    } });
    return h('div', { class: 'pg-settings-info' }, h('h3', null, 'So sehen die Tachos aus'), wrap, note);
  }

  // ---- Seite zusammensetzen
  const secEls = sections.map(sec => {
    const cards = sec.cards.map(cardFor).filter(Boolean);
    if (!cards.length) return null;
    return h('section', { class: 'pg-settings-section', id: `pg-settings-${sec.id}`, tabindex: '-1', 'aria-labelledby': `pg-settings-${sec.id}-h` },
      h('h2', { class: 'pg-settings-section__title', id: `pg-settings-${sec.id}-h` }, sec.title),
      h('div', { class: 'pg-settings-cards' }, cards.map(c => c.el)));
  });

  // ---- Speicherleiste
  const barText = h('span', { class: 'pg-settings-bar__text', role: 'status', 'aria-live': 'polite' });
  const discardBtn = h('button', { type: 'button', class: 'btn', onclick: () => {
    form.discard(); for (const x of extras) x.discard(); keptDraft = null;
    previewTheme(null);
  } }, 'Verwerfen');
  const saveBtn = h('button', { type: 'button', class: 'btn btn--primary', onclick: () => save() }, 'Speichern');
  const bar = h('div', { class: 'pg-settings-bar', 'aria-label': 'Änderungen speichern', role: 'region' }, barText, h('div', { class: 'row' }, discardBtn, saveBtn));

  const sub = status && status.local === false ? 'Zugriff von einem anderen Gerät' : 'Grundeinstellungen sichtbar, Schwellwerte unter „Erweitert“';
  replace(root, pageHeader('Einstellungen', sub), tabs, h('div', { class: 'pg-settings-body' }, secEls), bar);

  // Aktiven Abschnitt in der Navigation markieren
  if ('IntersectionObserver' in window) {
    const io = new IntersectionObserver((entries) => {
      for (const en of entries) if (en.isIntersecting) {
        for (const a of tabs.children) a.toggleAttribute('aria-current', a.dataset.target === en.target.id.replace('pg-settings-', ''));
      }
    }, { rootMargin: '-45% 0px -50% 0px' });
    root.querySelectorAll('.pg-settings-section').forEach(s => io.observe(s));
    teardown.push(() => io.disconnect());
  }
  const nav = document.querySelector('.nav');
  const setTop = () => { if (root && nav) root.style.setProperty('--pg-settings-top', `${nav.offsetHeight}px`); };
  setTop();
  window.addEventListener('resize', setTop);
  teardown.push(() => window.removeEventListener('resize', setTop));
  const beforeUnload = (e) => { if (dirtyCount()) { e.preventDefault(); e.returnValue = ''; } };
  window.addEventListener('beforeunload', beforeUnload);
  teardown.push(() => window.removeEventListener('beforeunload', beforeUnload));
  teardown.push(() => { keptDraft = dirtyCount() ? form.snapshot() : null; for (const x of extras) x.keep && x.keep(); });

  let saving = false;
  function dirtyCount() { return form.changed().length + extras.reduce((n, x) => n + x.dirtyCount(), 0); }

  function refresh() {
    for (const f of fields) f.sync();
    const n = dirtyCount();
    const bad = form.hasErrors();
    bar.classList.toggle('pg-settings-bar--dirty', n > 0);
    saveBtn.disabled = saving || !n || bad;
    discardBtn.disabled = saving || !n;
    if (saving) barText.textContent = 'Wird gespeichert …';
    else if (bad) barText.textContent = 'Bitte die markierten Felder korrigieren.';
    else barText.textContent = n ? `${n} ${n === 1 ? 'Änderung' : 'Änderungen'} nicht gespeichert` : 'Alle Änderungen gespeichert';
  }

  async function save() {
    if (saving) return;
    saving = true; refresh();
    const payload = form.payload();
    const themeChanged = 'theme' in payload;
    try {
      if (Object.keys(payload).length) {
        const res = await admin.put('/api/v2/admin/settings', payload);
        form.load(res && !res._demo ? res : { ...form.savedAll(), ...payload, ...maskSecrets(payload) });
        if ('server_module_enabled' in payload) setTimeout(refreshCapabilities, 2500);   // P15: Stufe neu laden (nach dem Neubinden)
      }
      for (const x of extras) await x.save();
      keptDraft = null;
      if (themeChanged) {
        previewTheme(null);
        // Ob die Vorgabe jetzt „ausdrücklich“ ist, weiß nur der Server (Empfehlung = Systemschema).
        api.get('/api/v2/meta/ui').then(applyServerUi).catch(() => applyServerUi({ theme: form.saved('theme'), explicit: true }));
      }
      toast('ok', 'Gespeichert. Die Werte gelten sofort.');
    } catch (e) {
      if (e.status === 422 && e.body && e.body.errors) { form.setServerErrors(e.body.errors); toast('error', 'Nicht gespeichert: Bitte die markierten Felder prüfen.'); scrollToError(); }
      else if (e.status === 401) { toast('error', 'Anmeldung abgelaufen. Bitte neu anmelden.'); setTimeout(() => start(ctx), 1200); }
      else toast('error', `Nicht gespeichert: ${e.message}`);
    } finally { saving = false; refresh(); }
  }

  function maskSecrets(p) {
    const o = {}; for (const k of Object.keys(p)) if (form.specs.get(k)?.secret) o[k] = true;
    for (const k of p._clear || []) o[k] = false;
    return o;
  }

  function scrollToError() {
    const bad = root.querySelector('.pg-settings-field--invalid');
    if (!bad) return;
    const det = bad.closest('details'); if (det) det.open = true;
    bad.scrollIntoView({ block: 'center' });
    const i = bad.querySelector('input, select'); if (i) i.focus({ preventScroll: true });
  }

  const toastEl = h('div', { class: 'pg-settings-toast', role: 'status', 'aria-live': 'polite', hidden: true });
  root.append(toastEl);
  let toastTimer = null;
  function toast(level, text) {
    toastEl.className = `pg-settings-toast pg-settings-toast--${level}`;
    toastEl.textContent = text; toastEl.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { toastEl.hidden = true; }, level === 'ok' ? 3000 : 7000);
  }
  teardown.push(() => clearTimeout(toastTimer));

  // Sprungziel aus der Adresse: #/settings/<abschnitt> (auch wenn sie sich beim Laden geändert hat)
  if (target) { const id = target; requestAnimationFrame(() => scrollToSection(id)); }
  ready = true;
  refresh();
}
