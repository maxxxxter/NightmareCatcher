// Eingabefelder der Einstellungen-Seite (P8), erzeugt aus dem Settings-Schema des Servers
// (GET /api/v2/admin/settings/schema). Jedes Feld liefert { el, sync() }:
// sync() liest den aktuellen Entwurf aus dem Formular-Zustand und aktualisiert Anzeige,
// Änderungsmarke, Fehlertext und den Knopf „Empfehlung“.
import { h, replace, uid } from '../../core/dom.js';

/** Zahl für die Anzeige (Komma als Dezimaltrenner). */
export function fmtValue(spec, v) {
  if (v === null || v === undefined || v === '') return '';
  if (spec.type === 'bool') return v ? 'an' : 'aus';
  if (spec.type === 'float' || spec.type === 'int') return String(v).replace('.', ',');
  return String(v);
}

function recommendation(spec) {
  if (spec.secret || spec.type === 'list' || spec.type === 'dict' || spec.type === 'bool') return null;
  const v = spec.choices ? choiceLabel(spec.key, spec.default) : fmtValue(spec, spec.default);
  if (v === '') return null;
  return `Empfehlung: ${v}${spec.unit ? `\u202f${spec.unit}` : ''}`;
}

/** Wandelt eine Texteingabe in den Wert für den Server; Fehler als { error }. */
export function parseInput(spec, raw) {
  if (spec.type === 'int' || spec.type === 'float') {
    const t = String(raw).trim().replace(',', '.');
    if (t === '') return { value: null, error: 'Bitte eine Zahl eingeben' };
    const n = Number(t);
    if (!Number.isFinite(n)) return { value: raw, error: 'Zahl erwartet' };
    if (spec.type === 'int' && !Number.isInteger(n)) return { value: raw, error: 'Ganze Zahl erwartet' };
    if (spec.min !== null && spec.min !== undefined && n < spec.min) return { value: n, error: `Mindestens ${fmtValue(spec, spec.min)}` };
    if (spec.max !== null && spec.max !== undefined && n > spec.max) return { value: n, error: `Höchstens ${fmtValue(spec, spec.max)}` };
    return { value: n };
  }
  return { value: raw };
}

/**
 * form: {
 *   value(key), saved(key), isDirty(key), error(key), set(key, value, error?), reset(key)
 * }
 */
export function createField(spec, form, { compact = false, label: labelText = null, ariaLabel = null } = {}) {
  const id = uid(`set-${spec.key}`);
  const helpId = `${id}-help`;
  const errId = `${id}-err`;
  const label = h('label', { class: 'pg-settings-field__label', for: id }, labelText || spec.label, labelText && ariaLabel ? h('span', { class: 'sr-only' }, ` (${ariaLabel})`) : null);
  const dirtyMark = h('span', { class: 'pg-settings-field__dirty', title: 'Geändert, noch nicht gespeichert', hidden: true }, '●');
  const err = h('div', { class: 'pg-settings-field__error', id: errId, role: 'alert', hidden: true });
  const helpText = [spec.help, recommendation(spec)].filter(Boolean);
  const help = h('div', { class: 'pg-settings-field__help', id: helpId, hidden: !helpText.length });
  const resetBtn = h('button', { type: 'button', class: 'pg-settings-link', hidden: true, onclick: () => { form.reset(spec.key); } }, 'Empfehlung übernehmen');
  let control; let read;

  if (spec.type === 'bool') {
    const input = h('input', { type: 'checkbox', role: 'switch', id, class: 'pg-settings-switch__input', 'aria-describedby': helpId,
      onchange: () => form.set(spec.key, input.checked) });
    control = h('span', { class: 'pg-settings-switch' }, input, h('span', { class: 'pg-settings-switch__track', 'aria-hidden': 'true' }));
    read = () => { input.checked = !!form.value(spec.key); };
    const row = h('div', { class: 'pg-settings-field pg-settings-field--bool', dataset: { key: spec.key } },
      h('div', { class: 'pg-settings-field__boolrow' }, control, label, dirtyMark), help, err);
    return finish(row);
  }

  if (spec.choices) {
    const sel = h('select', { id, class: 'pg-settings-input', 'aria-describedby': helpId, onchange: () => form.set(spec.key, sel.value) },
      spec.choices.map(c => h('option', { value: c }, choiceLabel(spec.key, c))));
    control = sel;
    read = () => { sel.value = form.value(spec.key) ?? ''; };
  } else if (spec.type === 'int' || spec.type === 'float') {
    const input = h('input', { id, class: 'pg-settings-input pg-settings-input--num num', type: 'text', inputmode: spec.type === 'int' && (spec.min ?? 0) >= 0 ? 'numeric' : 'decimal',
      autocomplete: 'off', 'aria-describedby': `${helpId} ${errId}`,
      oninput: () => { const r = parseInput(spec, input.value); form.set(spec.key, r.error ? input.value : r.value, r.error || null); } });
    control = h('span', { class: 'pg-settings-num' }, input, spec.unit ? h('span', { class: 'pg-settings-num__unit muted' }, spec.unit) : null);
    read = () => { if (document.activeElement !== input) input.value = fmtValue(spec, form.value(spec.key)); };
  } else if (spec.secret) {
    const input = h('input', { id, class: 'pg-settings-input', type: 'password', autocomplete: 'new-password', spellcheck: 'false',
      'aria-describedby': helpId, oninput: () => form.set(spec.key, input.value) });
    const show = h('button', { type: 'button', class: 'btn btn--flat pg-settings-eye', 'aria-pressed': 'false', 'aria-label': `${spec.label} anzeigen`,
      onclick: () => { const on = input.type === 'password'; input.type = on ? 'text' : 'password'; show.setAttribute('aria-pressed', String(on)); show.textContent = on ? 'Verbergen' : 'Zeigen'; } }, 'Zeigen');
    // „Entfernen“: leere Eingabe heißt „behalten“, darum wird das Löschen extra als _clear geschickt.
    const remove = h('button', { type: 'button', class: 'btn btn--flat pg-settings-eye', hidden: true,
      onclick: () => form.clearSecret(spec.key, !form.isCleared(spec.key)) }, 'Entfernen');
    control = h('span', { class: 'pg-settings-secret' }, input, show, remove);
    read = () => {
      const isSet = form.saved(spec.key) === true;
      const cleared = !!(form.isCleared && form.isCleared(spec.key));
      input.placeholder = cleared ? 'wird beim Speichern entfernt' : isSet ? '•••••• gespeichert, leer lassen zum Behalten' : 'nicht gesetzt';
      const v = form.value(spec.key);
      if (document.activeElement !== input) input.value = typeof v === 'string' ? v : '';
      remove.hidden = !isSet || !form.clearSecret;
      remove.textContent = cleared ? 'Behalten' : 'Entfernen';
      remove.setAttribute('aria-label', cleared ? `${spec.label} doch behalten` : `${spec.label} entfernen`);
    };
  } else {
    const input = h('input', { id, class: 'pg-settings-input', type: inputType(spec.key), autocomplete: 'off', spellcheck: 'false',
      'aria-describedby': helpId, oninput: () => form.set(spec.key, input.value) });
    if (spec.key.endsWith('_hours_start') || spec.key.endsWith('_hours_end')) { input.placeholder = 'HH:MM'; input.pattern = '([01]\\d|2[0-3]):[0-5]\\d'; }
    control = input;
    read = () => { if (document.activeElement !== input) input.value = form.value(spec.key) ?? ''; };
  }

  const row = h('div', { class: `pg-settings-field${compact ? ' pg-settings-field--compact' : ''}`, dataset: { key: spec.key } },
    h('div', { class: 'pg-settings-field__head' }, label, dirtyMark),
    control,
    h('div', { class: 'pg-settings-field__foot' }, help, resetBtn),
    err);
  return finish(row);

  function finish(el) {
    function sync() {
      read();
      replace(help, helpText.join(' · '));
      const e = form.error(spec.key);
      err.textContent = e || '';
      err.hidden = !e;
      el.classList.toggle('pg-settings-field--invalid', !!e);
      const input = el.querySelector('input, select');
      if (input) { if (e) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid'); }
      dirtyMark.hidden = !form.isDirty(spec.key);
      const differs = !spec.secret && spec.type !== 'list' && spec.type !== 'bool' && spec.default !== '' && spec.default !== null
        && String(form.value(spec.key)) !== String(spec.default);
      resetBtn.hidden = !differs;
    }
    return { el, sync, key: spec.key };
  }
}

function inputType(key) {
  if (key.endsWith('_url')) return 'url';
  if (key === 'mail_to' || key === 'mail_from') return 'text';  // mehrere Adressen erlaubt
  return 'text';
}

const CHOICE_LABELS = {
  theme: { unifi: 'UniFi (dunkel)', hell: 'Hell', radler: 'Radler Labs' },
  ui_open_mode: { window: 'Eigenem Fenster', browser: 'Browser' },
  notify_min_severity: { info: 'Allen Meldungen', warning: 'Warnungen und kritischen', critical: 'Nur kritischen' },
};
export function choiceLabel(key, c) { return (CHOICE_LABELS[key] && CHOICE_LABELS[key][c]) || c; }

/**
 * Editor für die Liste der Geräte-Wächter: [{ name, host, port|null }].
 * Ändert den Entwurf bei jeder Eingabe über form.set(key, liste, fehler?).
 */
export function createWatchEditor(spec, form) {
  const id = uid('watch');
  const body = h('tbody');
  const dirtyMark = h('span', { class: 'pg-settings-field__dirty', title: 'Geändert, noch nicht gespeichert', hidden: true }, '●');
  const err = h('div', { class: 'pg-settings-field__error', role: 'alert', hidden: true });
  const table = h('table', { class: 'pg-settings-watch', 'aria-labelledby': id },
    h('thead', null, h('tr', null, h('th', { scope: 'col' }, 'Name'), h('th', { scope: 'col' }, 'Adresse (IP oder Name)'),
      h('th', { scope: 'col' }, 'TCP-Port'), h('th', null, h('span', { class: 'sr-only' }, 'Aktion')))),
    body);
  const empty = h('p', { class: 'muted pg-settings-watch__empty' }, 'Noch keine Geräte. Typisch: TV-Box, NAS, Drucker oder ein Spiele-Server.');
  const add = h('button', { type: 'button', class: 'btn', onclick: () => { const l = current(); l.push({ name: '', host: '', port: null }); commit(l, true); } }, '+ Gerät hinzufügen');
  const el = h('div', { class: 'pg-settings-field pg-settings-field--wide', dataset: { key: spec.key } },
    h('div', { class: 'pg-settings-field__head' }, h('span', { class: 'pg-settings-field__label', id }, spec.label), dirtyMark),
    h('div', { class: 'pg-settings-field__help' }, 'Ohne Port prüft der Server per Ping, mit Port per TCP-Verbindung (Dienst-Check).'),
    h('div', { class: 'pg-settings-tablewrap' }, table), empty, h('div', { class: 'row' }, add), err);

  function current() { return (form.value(spec.key) || []).map(t => ({ ...t })); }
  function validate(list) {
    for (const [i, t] of list.entries()) {
      if (!String(t.host || '').trim()) return `Zeile ${i + 1}: Adresse fehlt`;
      if (t.port !== null && t.port !== undefined && t.port !== '' && !(Number.isInteger(+t.port) && +t.port >= 1 && +t.port <= 65535)) return `Zeile ${i + 1}: Port 1 bis 65535`;
    }
    return null;
  }
  function commit(list, rerender) {
    const clean = list.map(t => ({ name: String(t.name || '').trim(), host: String(t.host || '').trim(), port: t.port === '' || t.port === null || t.port === undefined ? null : (Number.isInteger(+t.port) ? +t.port : t.port) }));
    form.set(spec.key, clean, validate(clean));
    if (rerender) render();
  }
  function render() {
    const list = current();
    replace(body, list.map((t, i) => {
      const upd = (field) => (e) => { const l = current(); l[i][field] = e.target.value; commit(l, false); };
      const name = h('input', { class: 'pg-settings-input', value: t.name || '', 'aria-label': `Name Zeile ${i + 1}`, placeholder: 'z. B. IPTV-Box', oninput: upd('name') });
      const host = h('input', { class: 'pg-settings-input', value: t.host || '', 'aria-label': `Adresse Zeile ${i + 1}`, placeholder: '192.168.1.60', spellcheck: 'false', oninput: upd('host') });
      const port = h('input', { class: 'pg-settings-input pg-settings-input--port num', value: t.port ?? '', inputmode: 'numeric', 'aria-label': `Port Zeile ${i + 1}`, placeholder: 'Ping', oninput: upd('port') });
      const del = h('button', { type: 'button', class: 'btn btn--flat', 'aria-label': `Zeile ${i + 1} entfernen`, onclick: () => { const l = current(); l.splice(i, 1); commit(l, true); } }, 'Entfernen');
      return h('tr', null, h('td', null, name), h('td', null, host), h('td', null, port), h('td', null, del));
    }));
    table.hidden = !list.length;
    empty.hidden = !!list.length;
  }
  let lastJson = null;
  return {
    el, key: spec.key,
    sync() {
      const json = JSON.stringify(form.value(spec.key) || []);
      if (json !== lastJson && !el.contains(document.activeElement)) { render(); }
      lastJson = json;
      const e = form.error(spec.key);
      err.textContent = e || ''; err.hidden = !e;
      dirtyMark.hidden = !form.isDirty(spec.key);
    },
  };
}
