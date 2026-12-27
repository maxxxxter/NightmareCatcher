// Sonderkarten der Einstellungen-Seite (P8): Farbschema, Admin-Passwort, Etagen,
// Programm (Autostart), Sicherung und Hintergrunddienste.
import { h, replace, uid } from '../../core/dom.js';
import { fmtDateTime, deviceTypeLabel, DASH } from '../../core/format.js';
import { THEMES, previewTheme, getChosenTheme } from '../../core/theme.js';
import { createCard, createChip, createEmpty, createTable } from '../../components/index.js';
import { setPassword } from './admin-api.js';

// ---------------------------------------------------------------------------
// Farbschema: drei Vorschaukacheln, jede mit eigenem data-theme (Tokens aus tokens.css)

export function createThemePicker({ form, spec }) {
  if (!spec) return { el: h('span') };
  const name = uid('theme');
  const choices = (spec.choices || THEMES.map(t => t.id));
  const label = (id) => (THEMES.find(t => t.id === id) || { label: id }).label;
  const tiles = choices.map(id => {
    const input = h('input', { type: 'radio', name, value: id, class: 'pg-settings-theme__radio',
      onchange: () => { form.set('theme', id); previewTheme(getChosenTheme() ? null : id); } });
    const preview = h('span', { class: 'pg-settings-theme__preview', 'data-theme': id, 'aria-hidden': 'true' },
      h('span', { class: 'pg-settings-theme__bar' }, h('span', { class: 'pg-settings-theme__dot' }), h('span', { class: 'pg-settings-theme__line' })),
      h('span', { class: 'pg-settings-theme__card' },
        h('span', { class: 'pg-settings-theme__line pg-settings-theme__line--text' }),
        h('span', { class: 'pg-settings-theme__meter' }, h('span', { class: 'pg-settings-theme__fill' })),
        h('span', { class: 'pg-settings-theme__swatches' },
          ['down', 'up', 'ok', 'warning', 'error'].map(c => h('span', { class: `pg-settings-theme__sw pg-settings-theme__sw--${c}` })))));
    return { id, input, el: h('label', { class: 'pg-settings-theme__tile' }, input, preview, h('span', { class: 'pg-settings-theme__name' }, label(id))) };
  });
  const dirtyMark = h('span', { class: 'pg-settings-field__dirty', title: 'Geändert, noch nicht gespeichert', hidden: true }, '●');
  const el = h('fieldset', { class: 'pg-settings-theme', dataset: { key: 'theme' } },
    h('legend', { class: 'pg-settings-field__label' }, spec.label, dirtyMark),
    h('div', { class: 'pg-settings-theme__tiles' }, tiles.map(t => t.el)),
    h('p', { class: 'muted pg-settings-field__help' }, 'Gilt für alle Browser, die im Menü oben links kein eigenes Farbschema gewählt haben. Die Auswahl wird sofort angezeigt und mit „Speichern“ übernommen.'));
  const local = h('p', { class: 'pg-settings-field__help', hidden: true });
  el.append(local);
  const sync = () => {
    const v = form.value('theme');
    const chosen = getChosenTheme();
    local.hidden = !chosen || chosen === v;
    local.textContent = chosen ? `Dieser Browser zeigt gerade „${label(chosen)}“, weil im Menü oben links ein eigenes Farbschema gewählt ist.` : '';
    for (const t of tiles) { t.input.checked = t.id === v; t.el.classList.toggle('pg-settings-theme__tile--on', t.id === v); }
    dirtyMark.hidden = !form.isDirty('theme');
  };
  return { el, sync, key: 'theme' };
}

// ---------------------------------------------------------------------------
// Admin-Passwort

export function createPasswordCard({ admin, status }) {
  const st = { ...(status || {}) };
  const pw1 = h('input', { type: 'password', id: uid('pw'), class: 'pg-settings-input', autocomplete: 'new-password', minlength: '6' });
  const pw2 = h('input', { type: 'password', id: uid('pw'), class: 'pg-settings-input', autocomplete: 'new-password' });
  const msg = h('div', { class: 'pg-settings-test__result', role: 'status' });
  const info = h('div', { class: 'pg-settings-kv' });
  const card = createCard({ title: 'Admin-Passwort' });
  const removeBtn = h('button', { type: 'button', class: 'btn', onclick: () => send('') }, 'Passwort entfernen');
  const saveBtn = h('button', { type: 'button', class: 'btn', onclick: () => {
    if (pw1.value.length < 6) return say('error', 'Mindestens 6 Zeichen.');
    if (pw1.value !== pw2.value) return say('error', 'Die beiden Eingaben stimmen nicht überein.');
    send(pw1.value);
  } }, 'Passwort speichern');

  function say(level, text) { replace(msg, createChip({ level, label: level === 'ok' ? 'OK' : 'Hinweis' }).el, ' ', text); }
  async function send(pw) {
    if (!pw && st.local === false && !confirmRemote()) return;
    try {
      const r = await admin.put('/api/v2/admin/password', { password: pw });
      if (r.success) {
        st.password_set = !!pw;
        if (st.local === false) setPassword(pw);
        pw1.value = ''; pw2.value = '';
      }
      say(r.success ? 'ok' : 'error', r.message || '');
      render();
    } catch (e) { say('error', e.message); }
  }
  function confirmRemote() {
    say('error', 'Entfernen geht nur direkt am Server-PC, sonst sperrst du dich von diesem Gerät aus.');
    return false;
  }
  function render() {
    card.update({ status: { level: st.password_set ? 'ok' : 'warning', label: st.password_set ? 'gesetzt' : 'nicht gesetzt' } });
    replace(info,
      h('span', { class: 'muted' }, 'Dieser Zugriff'), h('span', null, st.local === false ? 'von einem anderen Gerät' : st.local ? 'direkt am Server-PC' : DASH),
      h('span', { class: 'muted' }, 'Andere Geräte'), h('span', null, st.password_set ? 'nur mit Passwort' : 'gesperrt, bis ein Passwort vergeben ist'));
    removeBtn.hidden = !st.password_set;
    saveBtn.textContent = st.password_set ? 'Passwort ändern' : 'Passwort vergeben';
  }
  card.setBody(
    h('p', { class: 'muted pg-settings-card__text' }, 'Am Server-PC selbst sind die Einstellungen immer offen. Von Handy, Tablet oder einem anderen PC aus braucht es dieses Passwort.'),
    info,
    h('div', { class: 'pg-settings-grid' },
      h('div', { class: 'pg-settings-field' }, h('label', { class: 'pg-settings-field__label', for: pw1.id }, 'Neues Passwort'), pw1, h('div', { class: 'pg-settings-field__help' }, 'Mindestens 6 Zeichen')),
      h('div', { class: 'pg-settings-field' }, h('label', { class: 'pg-settings-field__label', for: pw2.id }, 'Wiederholen'), pw2)),
    h('div', { class: 'pg-settings-test' }, saveBtn, removeBtn, msg));
  render();
  return card;
}

// ---------------------------------------------------------------------------
// Etagen der UniFi-Geräte (PUT /api/v2/admin/floor-map). Änderungen laufen über die Speicherleiste.

const NONE = '__none__';
let keptFloors = null;

export function createFloorsCard({ admin, onChange }) {
  const card = createCard({ title: 'Etagen der Netzwerkgeräte', subtitle: 'für Etagen-Kacheln und Diagnose' });
  let devices = [];
  let floors = [];
  let changes = keptFloors ? { ...keptFloors } : {};    // mac → Etage oder NONE
  keptFloors = null;
  const table = createTable({ columns: [], rows: [], rowKey: 'device_mac', maxHeight: 420, empty: 'Keine Geräte bekannt' });
  card.setBody(h('p', { class: 'muted pg-settings-card__text' }, 'Die Etage wird aus dem Gerätenamen erkannt (z. B. „AP 1.OG“). Hier lässt sie sich je Gerät festlegen. „Keine Etage“ schaltet die Erkennung für das Gerät ab.'),
    h('div', { class: 'pg-settings-floors' }, createEmpty({ icon: 'soon', title: 'Geräte werden geladen …', compact: true }).el));

  const current = (d) => (d.device_mac in changes ? changes[d.device_mac] : (d.floor_source === 'manual' && !d.floor ? NONE : d.floor || ''));

  function render() {
    const wrap = card.body.querySelector('.pg-settings-floors');
    if (!devices.length) {
      replace(wrap, createEmpty({ icon: 'empty', compact: true, title: 'Noch keine UniFi-Geräte', text: 'Sobald der Controller verbunden ist, erscheinen hier Switches und Access Points.' }).el);
      return;
    }
    table.update({
      columns: [
        { key: 'device_name', label: 'Gerät', sortable: true, format: (v, d) => h('span', null, v || d.device_mac, h('span', { class: 'muted' }, ` · ${deviceTypeLabel(d.device_type)}`)) },
        { key: 'ip', label: 'IP', format: v => v || DASH },
        { key: 'floor', label: 'Etage', sortable: true, sortValue: d => current(d), format: (_v, d) => floorSelect(d) },
      ],
      rows: devices,
      sort: { key: 'device_name', dir: 'asc' },
    });
    replace(wrap, table.el);
  }

  function floorSelect(d) {
    const cur = current(d);
    const sel = h('select', { class: 'pg-settings-input pg-settings-input--floor', 'aria-label': `Etage für ${d.device_name || d.device_mac}`,
      onchange: () => {
        const orig = d.floor_source === 'manual' && !d.floor ? NONE : (d.floor || '');
        if (sel.value === orig) delete changes[d.device_mac]; else changes[d.device_mac] = sel.value;
        sel.closest('tr')?.classList.toggle('pg-settings-row--dirty', d.device_mac in changes);
        onChange();
      } },
      cur === '' ? h('option', { value: '' }, '– nicht erkannt –') : null,
      floors.map(f => h('option', { value: f }, f)),
      h('option', { value: NONE }, 'Keine Etage'));
    sel.value = cur;
    const tag = d.floor && d.floor_source !== 'manual' && !(d.device_mac in changes) ? h('span', { class: 'muted pg-settings-tag' }, ' automatisch') : null;
    return h('span', null, sel, tag);
  }

  async function load() {
    try {
      const [devs, fl] = await Promise.all([admin.get('/api/v2/unifi/devices'), admin.get('/api/v2/meta/floors').catch(() => [])]);
      devices = devs || [];
      floors = [...new Set([...(fl || []), ...devices.map(d => d.floor).filter(Boolean)])];
      render();
    } catch (e) {
      replace(card.body.querySelector('.pg-settings-floors'), createEmpty({ icon: 'error', compact: true, title: 'Geräte nicht geladen', text: e.message }).el);
    }
  }
  load();

  return {
    el: card.el,
    dirtyCount: () => Object.keys(changes).length,
    discard() { changes = {}; render(); },
    keep() { keptFloors = Object.keys(changes).length ? { ...changes } : null; },
    async save() {
      if (!Object.keys(changes).length) return;
      const body = {};
      for (const [mac, f] of Object.entries(changes)) body[mac] = f === NONE ? null : f;
      await admin.put('/api/v2/admin/floor-map', body);
      for (const d of devices) if (d.device_mac in changes) { const f = changes[d.device_mac]; d.floor = f === NONE ? null : f; d.floor_source = 'manual'; }
      changes = {};
      render();
    },
  };
}

// ---------------------------------------------------------------------------
// Programm: Autostart des Servers

export function createProgramCard({ admin }) {
  const card = createCard({ title: 'Programm' });
  const input = h('input', { type: 'checkbox', role: 'switch', id: uid('autostart'), class: 'pg-settings-switch__input', disabled: true });
  const msg = h('span', { class: 'pg-settings-test__result', role: 'status' });
  input.addEventListener('change', async () => {
    input.disabled = true;
    try {
      const r = await admin.put('/api/v2/admin/autostart', { enabled: input.checked });
      input.checked = !!r.enabled;
      replace(msg, createChip({ level: 'ok', label: r.enabled ? 'an' : 'aus' }).el, ' ', r.enabled ? 'Startet mit Windows.' : 'Startet nicht mehr automatisch.');
    } catch (e) { input.checked = !input.checked; replace(msg, createChip({ level: 'error', label: 'Fehler' }).el, ' ', e.message); }
    finally { input.disabled = false; }
  });
  card.setBody(
    h('div', { class: 'pg-settings-field pg-settings-field--bool' },
      h('div', { class: 'pg-settings-field__boolrow' }, h('span', { class: 'pg-settings-switch' }, input, h('span', { class: 'pg-settings-switch__track', 'aria-hidden': 'true' })),
        h('label', { class: 'pg-settings-field__label', for: input.id }, 'Server mit Windows starten')),
      h('div', { class: 'pg-settings-field__help' }, 'Wirkt sofort, ohne „Speichern“.'), msg));
  admin.get('/api/v2/admin/autostart').then((r) => {
    input.checked = !!r.enabled; input.disabled = !r.supported;
    if (!r.supported) replace(msg, h('span', { class: 'muted' }, 'Nur unter Windows verfügbar.'));
  }).catch((e) => replace(msg, h('span', { class: 'muted' }, `Nicht verfügbar: ${e.message}`)));
  return card;
}

// ---------------------------------------------------------------------------
// Sicherung: Export, Import, Schwellwerte auf Empfehlung

export function createBackupCard({ admin, form, onImported }) {
  const card = createCard({ title: 'Sicherung' });
  const msg = h('div', { class: 'pg-settings-test__result', role: 'status' });
  const say = (level, text) => replace(msg, createChip({ level, label: level === 'ok' ? 'OK' : level === 'warning' ? 'Hinweis' : 'Fehler' }).el, ' ', text);
  const file = h('input', { type: 'file', accept: 'application/json,.json', class: 'sr-only', id: uid('import'), onchange: async () => {
    const f = file.files && file.files[0];
    file.value = '';
    if (!f) return;
    try {
      const data = JSON.parse(await f.text());
      const r = await admin.post('/api/v2/admin/settings/import', data);
      say(r.success === false ? 'error' : 'ok', r.message || 'Importiert.');
      if (r.success !== false) setTimeout(onImported, 800);
    } catch (e) {
      if (e instanceof SyntaxError) say('error', 'Die Datei ist keine gültige Sicherung (kein JSON).');
      else if (e.body && e.body.errors) say('error', `Ungültige Werte: ${Object.entries(e.body.errors).map(([k, v]) => `${k}: ${v}`).join('; ')}`);
      else say('error', e.message);
    }
  } });
  // Zugangsdaten nur nach ausdrücklicher Bestätigung (Konzept 2.1, Regel 4; POST mit confirm).
  const withSecrets = h('input', { type: 'checkbox', id: uid('secrets') });
  const exportBtn = h('button', { type: 'button', class: 'btn', onclick: async () => {
    try {
      const data = withSecrets.checked
        ? await admin.post('/api/v2/admin/settings/export', { include_secrets: true, confirm: true })
        : await admin.get('/api/v2/admin/settings/export');
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const a = h('a', { href: URL.createObjectURL(blob), download: `nightmarecatcher-einstellungen-${new Date().toISOString().slice(0, 10)}.json` });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      if (data.secrets_included) say('warning', 'Sicherung heruntergeladen. Sie enthält Passwörter und Tokens im Klartext, bitte sicher aufbewahren.');
      else say('ok', `Sicherung heruntergeladen, ohne Zugangsdaten${data.secrets_omitted && data.secrets_omitted.length ? ` (${data.secrets_omitted.length} nach dem Einspielen neu eingeben)` : ''}.`);
      withSecrets.checked = false;
    } catch (e) { say('error', e.message); }
  } }, 'Sicherung herunterladen');
  const secretsLabel = h('label', { for: withSecrets.id, class: 'muted' }, withSecrets, ' Zugangsdaten im Klartext mitspeichern');
  const importBtn = h('label', { class: 'btn', for: file.id, tabindex: '0', role: 'button',
    onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); file.click(); } } }, 'Sicherung einspielen …');
  const thresholdKeys = [...form.specs.values()].filter(s => s.threshold).map(s => s.key);
  const resetBtn = h('button', { type: 'button', class: 'btn', onclick: () => {
    let n = 0;
    for (const k of thresholdKeys) { const s = form.specs.get(k); if (JSON.stringify(form.value(k)) !== JSON.stringify(s.default)) { form.set(k, structuredClone(s.default)); n += 1; } }
    say(n ? 'warning' : 'ok', n ? `${n} Werte auf Empfehlung gesetzt. Zum Übernehmen unten „Speichern“.` : 'Alle Schwellwerte entsprechen schon der Empfehlung.');
  } }, 'Alle Schwellwerte auf Empfehlung');
  card.setBody(
    h('p', { class: 'muted pg-settings-card__text' }, 'Die Sicherung enthält alle Einstellungen und die Etagen-Zuordnung, nicht das Admin-Passwort und nicht die Rolle als Heimnetz-Server. Passwörter und Tokens nur, wenn du es unten ausdrücklich ankreuzt.'),
    h('div', { class: 'pg-settings-test' }, exportBtn, importBtn, file),
    h('div', { class: 'pg-settings-test' }, secretsLabel),
    h('div', { class: 'pg-settings-test' }, resetBtn, h('span', { class: 'muted' }, `${thresholdKeys.length} Schwellwerte und Intervalle`)),
    msg);
  return card;
}

// ---------------------------------------------------------------------------
// Hintergrunddienste (GET /api/v2/admin/loops)

export function createLoopsCard({ admin }) {
  const card = createCard({ title: 'Hintergrunddienste', subtitle: 'Zustand der Messschleifen' });
  const table = createTable({
    columns: [
      { key: 'name', label: 'Dienst', sortable: true },
      { key: 'running', label: 'Zustand', format: (v, r) => (r && r.paused ? createChip({ level: 'unknown', label: 'ruht' }).el : createChip({ level: v ? 'ok' : 'error', label: v ? 'läuft' : 'gestoppt' }).el) },
      { key: 'restarts', label: 'Neustarts', align: 'right', sortable: true },
      { key: 'last_error', label: 'Letzter Fehler', format: (v, r) => (v ? h('span', null, v, r.last_error_ts ? h('span', { class: 'muted' }, ` · ${fmtDateTime(r.last_error_ts * 1000)}`) : null) : DASH) },
    ],
    rows: [], rowKey: 'name', maxHeight: 300, empty: 'Keine Dienste gemeldet (Server ohne Hintergrunddienste gestartet?)',
  });
  const reload = h('button', { type: 'button', class: 'btn btn--flat', onclick: () => load() }, 'Aktualisieren');
  card.update({ actions: [reload] });
  card.setBody(table.el);
  async function load() {
    try {
      const rows = await admin.get('/api/v2/admin/loops');
      table.update({ rows: rows || [] });
      const bad = (rows || []).filter(r => !r.running && !r.paused).length;
      card.update({ status: { level: bad ? 'error' : (rows || []).some(r => r.restarts) ? 'warning' : 'ok', label: bad ? `${bad} gestoppt` : 'alle laufen' } });
    } catch (e) { card.setBody(createEmpty({ icon: 'error', compact: true, title: 'Nicht geladen', text: e.message }).el); }
  }
  load();
  return card;
}
