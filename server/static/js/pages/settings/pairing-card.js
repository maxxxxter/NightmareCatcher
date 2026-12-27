// Karte „Agenten koppeln“ der Einstellungen-Seite (Konzept 2.1 Regel 3, Paket P13).
//
// Zeigt den 6-stelligen Kopplungscode (POST /api/v2/admin/pairing/code), die Adressen,
// unter denen Agenten den Server erreichen, den mDNS-Zustand und die gekoppelten
// Agenten (Entfernen: DELETE /api/v2/admin/pairing/agents/{id}). Vertrag: docs/api-v2.md,
// Abschnitt „Kopplung“. Ohne Server-Modul (Stufe 1) erklärt die Karte nur, wie es geht.
//
// Solange die Seite offen ist, fragt die Karte den Zustand alle 4 s ab, damit ein
// frisch gekoppelter Agent und das Ablaufen des Codes ohne Neuladen erscheinen.
import { h, replace } from '../../core/dom.js';
import { fmtDateTime, DASH } from '../../core/format.js';
import { createCard, createChip, createEmpty, createTable } from '../../components/index.js';

const POLL_MS = 4000;

function fmtCode(code) {
  return code && code.length === 6 ? `${code.slice(0, 3)} ${code.slice(3)}` : (code || '');
}

function fmtLeft(s) {
  const n = Math.max(0, Math.round(s));
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`;
}

export function createPairingCard({ admin }) {
  const card = createCard({ title: 'Agenten koppeln', subtitle: 'weitere PCs per Code verbinden' });
  let state = null;
  let timer = null;
  let tick = null;
  let destroyed = false;
  let expiresAt = null;   // Ablauf des Codes nach der Uhr dieses Browsers
  let busy = false;

  const msg = h('div', { class: 'pg-settings-test__result', role: 'status', 'aria-live': 'polite' });
  const codeBox = h('div', { class: 'pg-settings-pair-code', 'aria-live': 'polite' });
  const table = createTable({
    columns: [
      { key: 'device_name', label: 'Gerät', sortable: true },
      { key: 'floor', label: 'Etage', format: (v) => v || DASH },
      { key: 'last_seen', label: 'Zuletzt gemeldet', sortable: true, format: (v) => (v ? fmtDateTime(v * 1000) : DASH) },
      { key: 'paired_at', label: 'Gekoppelt', format: (v) => (v ? fmtDateTime(v * 1000) : DASH) },
      { key: 'id', label: '', sortable: false, align: 'right', format: (v, r) => h('button', {
        type: 'button', class: 'btn btn--flat', 'aria-label': `${r.device_name} entfernen`,
        onclick: () => removeAgent(r),
      }, 'Entfernen') },
    ],
    rows: [], rowKey: 'id', maxHeight: 300, empty: 'Noch kein Agent gekoppelt',
  });

  function say(level, text) { replace(msg, text ? createChip({ level, label: level === 'ok' ? 'OK' : 'Hinweis' }).el : '', text ? ` ${text}` : ''); }

  async function load() {
    try {
      state = await admin.get('/api/v2/admin/pairing');
    } catch (e) {
      if (e.status === 404 || e.status === 501) {
        card.setBody(createEmpty({ icon: 'soon', compact: true, title: 'Noch nicht verfügbar', text: 'Dieser Server kennt die Kopplung noch nicht.' }).el);
        stop();
        return;
      }
      say('error', e.message);
      return;
    }
    if (destroyed) return;
    const p = state.pairing || {};
    expiresAt = p.code ? Date.now() + (p.ttl_seconds || 0) * 1000 : null;
    render();
  }

  async function createCode() {
    if (busy) return;
    busy = true; say('info', 'Code wird erzeugt …');
    try {
      state = await admin.post('/api/v2/admin/pairing/code', {});
      const p = state.pairing || {};
      expiresAt = p.code ? Date.now() + (p.ttl_seconds || 0) * 1000 : null;
      say('', '');
      render();
    } catch (e) {
      const body = e.body && e.body.detail;
      say('error', (body && body.message) || e.message);
    } finally { busy = false; }
  }

  async function cancelCode() {
    try {
      state = await admin.del('/api/v2/admin/pairing/code');
      expiresAt = null;
      render();
    } catch (e) { say('error', e.message); }
  }

  async function removeAgent(r) {
    if (!window.confirm(`Agent „${r.device_name}“ entfernen? Er kann sich danach erst nach einer neuen Kopplung wieder melden.`)) return;
    try {
      const res = await admin.del(`/api/v2/admin/pairing/agents/${encodeURIComponent(r.id)}`);
      say('ok', (res && res.message) || 'Agent entfernt.');
      load();
    } catch (e) { say('error', e.message); }
  }

  function renderCode() {
    const p = (state && state.pairing) || {};
    if (!p.code || !expiresAt || Date.now() >= expiresAt) {
      replace(codeBox,
        h('button', { type: 'button', class: 'btn btn--primary', onclick: createCode }, 'Kopplungscode erzeugen'),
        h('span', { class: 'muted' }, ' gilt 10 Minuten für einen Agenten'));
      return;
    }
    const left = (expiresAt - Date.now()) / 1000;
    replace(codeBox,
      h('div', { class: 'pg-settings-pair-code__digits', 'aria-label': `Kopplungscode ${p.code.split('').join(' ')}` }, fmtCode(p.code)),
      h('div', { class: 'muted' }, `noch ${fmtLeft(left)} gültig · `,
        h('button', { type: 'button', class: 'btn btn--flat', onclick: createCode }, 'Neuer Code'),
        h('button', { type: 'button', class: 'btn btn--flat', onclick: cancelCode }, 'Verwerfen')));
  }

  function render() {
    if (!state) return;
    const local = state.stage !== 'server';
    const agents = state.agents || [];
    card.update({ status: local ? { level: 'unknown', label: 'Server-Modul aus' }
      : { level: agents.length ? 'ok' : 'unknown', label: agents.length ? `${agents.length} gekoppelt` : 'keine Agenten' } });
    if (local) {
      card.setBody(h('p', { class: 'muted pg-settings-card__text' },
        'Agenten anderer PCs melden nur an einen Heimnetz-Server. Oben „Dieses Gerät ist der Heimnetz-Server“ einschalten und speichern, dann erscheint hier der Kopplungscode.'));
      return;
    }
    const mdns = state.mdns || {};
    const mdnsText = mdns.active ? 'Agenten finden diesen Server von selbst (mDNS).'
      : mdns.enabled && mdns.available === false ? 'Automatische Suche nicht verfügbar: Agenten brauchen die Adresse.'
        : mdns.enabled ? 'Automatische Suche startet …' : 'Automatische Suche (mDNS) ist aus: Agenten brauchen die Adresse.';
    const urls = state.urls || [];
    const body = [
      h('p', { class: 'muted pg-settings-card__text' },
        'Am anderen PC den NightmareCatcher-Agenten öffnen, „Mit Server koppeln“ wählen und den Code eingeben. Der Agent bekommt dabei sein eigenes Zugangs-Token; Messtakt, Ziele und Schwellen übernimmt er von hier.'),
      codeBox,
      h('div', { class: 'pg-settings-kv' },
        h('span', { class: 'muted' }, 'Suche im Heimnetz'), h('span', null, mdnsText),
        h('span', { class: 'muted' }, 'Adresse für Agenten'), h('span', null, urls.length ? urls.join(' · ') : DASH)),
      table.el,
      msg,
    ];
    if (agents.length && !state.shared_token_set) {
      body.splice(3, 0, h('p', { class: 'muted pg-settings-field__help' },
        'Seit ein Agent gekoppelt ist, nimmt der Server nur noch Agenten mit gültigem Token an. Ältere Agenten ohne Kopplung bitte ebenfalls koppeln.'));
    }
    card.setBody(...body);
    table.update({ rows: agents });
    renderCode();
  }

  function stop() {
    clearInterval(timer); clearInterval(tick);
    timer = tick = null;
  }

  card.setBody(createEmpty({ icon: 'soon', compact: true, title: 'Wird geladen …' }).el);
  load();
  timer = setInterval(() => { if (!document.hidden) load(); }, POLL_MS);
  tick = setInterval(() => { if (expiresAt) renderCode(); }, 1000);
  card.destroy = () => { destroyed = true; stop(); };
  return card;
}
