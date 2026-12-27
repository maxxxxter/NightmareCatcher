// Karte „Rollenwechsel“ der Einstellungen-Seite (P14, Konzept 2.1 Regel 2).
//
// - Stufe 1 (lokal): Dieser PC übergibt an einen anderen Heimnetz-Server. Adresse und
//   Kopplungscode des Servers (oder ein Agent-Token) eingeben, prüfen, übergeben. Danach ruht die eigene Auswertung und die
//   Historie wird einmalig hochgeladen (GET/POST /api/v2/role…).
// - Agent eines anderen Servers: Stand des Hochladens, „Erneut versuchen“, „Wieder selbst
//   auswerten“.
// - Server-Modul an: Liste der PCs, deren Historie übernommen wurde (/api/v2/migration/imports).
import { h } from '../../core/dom.js';
import { fmtDateTime } from '../../core/format.js';
import { createCard, createEmpty } from '../../components/index.js';
import { getCapabilities } from '../../core/capabilities.js';

const UPLOAD_LABEL = {
  none: 'nichts hochzuladen', pending: 'wartet', running: 'lädt hoch', done: 'fertig', failed: 'gestoppt',
};
const UPLOAD_LEVEL = { done: 'ok', running: 'warning', pending: 'warning', failed: 'error', none: 'unknown' };

function sumProgress(progress) {
  let total = 0, imported = 0, remaining = 0;
  for (const p of Object.values(progress || {})) {
    total += p.total || 0; imported += p.imported || 0; remaining += p.remaining || 0;
  }
  return { total, imported, remaining };
}

export function createRoleCard({ admin }) {
  const card = createCard({ title: 'Rollenwechsel', subtitle: 'Historie an einen anderen Heimnetz-Server übergeben' });
  let timer = null;
  let disposed = false;

  function schedule(ms) {
    clearTimeout(timer);
    if (!disposed) timer = setTimeout(load, ms);
  }

  async function act(url, body, msgEl) {
    msgEl.textContent = 'Einen Moment …';
    try {
      const res = await admin.post(url, body);
      return res;
    } catch (e) {
      const d = e.body && e.body.detail;
      msgEl.textContent = (d && (d.message || d)) || e.message;
      return null;
    }
  }

  function standaloneForm() {
    const msg = h('p', { class: 'muted', role: 'status', 'aria-live': 'polite' });
    const url = h('input', { type: 'text', class: 'pg-settings-input', placeholder: 'http://192.168.1.10:8000', autocomplete: 'off', 'aria-label': 'Adresse des Heimnetz-Servers' });
    const code = h('input', { type: 'text', class: 'pg-settings-input', placeholder: '123 456', inputmode: 'numeric', maxlength: '7', autocomplete: 'off', 'aria-label': 'Kopplungscode vom Server' });
    const token = h('input', { type: 'password', class: 'pg-settings-input', placeholder: 'nur ohne Kopplungscode', autocomplete: 'off', 'aria-label': 'Agent-Token' });
    let armed = false;
    const payload = () => ({ server_url: url.value.trim(), pairing_code: code.value.trim(), agent_token: token.value.trim() });
    const found = h('div', { class: 'row' });
    const showFound = (list) => found.replaceChildren(...list.map(e => h('button', { type: 'button', class: 'btn', onclick: () => { url.value = e.url; code.focus(); } },
      `${e.name} (${e.url.replace(/^https?:\/\//, '')})`)));
    const findBtn = h('button', { type: 'button', class: 'btn btn--flat', onclick: async () => {
      msg.textContent = 'Suche im Heimnetz …';
      let list = [];
      try { list = await admin.get('/api/v2/role/discover'); } catch (e) { msg.textContent = e.message; return; }
      showFound(list);
      if (list.length === 1 && !url.value.trim()) url.value = list[0].url;   // genau einer: gleich eintragen
      msg.textContent = list.length === 1 ? `Server „${list[0].name}“ gefunden. Jetzt den Kopplungscode eingeben.`
        : list.length ? 'Server auswählen, dann den Kopplungscode eingeben.' : 'Kein Server gefunden. Adresse bitte von Hand eingeben.';
    } }, 'Server im Heimnetz suchen');
    const checkBtn = h('button', { type: 'button', class: 'btn', onclick: async () => {
      const r = await act('/api/v2/role/check', payload(), msg);
      if (r) msg.textContent = r.message + (r.version ? ` (Version ${r.version})` : '');
    } }, 'Verbindung prüfen');
    const goBtn = h('button', { type: 'button', class: 'btn btn--primary', onclick: async () => {
      if (!armed) {
        armed = true;
        goBtn.textContent = 'Wirklich übergeben';
        msg.textContent = 'Danach fragt nur noch der Server UniFi ab, misst, wertet aus und benachrichtigt. Die Daten hier bleiben erhalten.';
        return;
      }
      const r = await act('/api/v2/role/agent', { ...payload(), server_name: null }, msg);
      armed = false; goBtn.textContent = 'An Server übergeben';
      if (r) render(r);
    } }, 'An Server übergeben');
    // P17: Hat die Hintergrund-Suche schon einen Server gefunden, gleich anbieten.
    const known = ((getCapabilities() || {}).network_servers) || [];
    if (known.length) {
      showFound(known);
      if (known.length === 1) { url.value = known[0].url; msg.textContent = `Server „${known[0].name}“ im Heimnetz gefunden. Jetzt den Kopplungscode eingeben.`; }
    }
    return h('div', { class: 'pg-settings-role' },
      h('p', { class: 'muted pg-settings-card__text' },
        'Wird ein anderer PC der Heimnetz-Server, lädt dieser PC seine bisherige Historie einmalig dorthin hoch und meldet danach als Agent. '
        + 'Die Messung an diesem PC läuft weiter und meldet an den Server. Die eigene UniFi-Abfrage und Auswertung ruhen, damit nichts doppelt läuft. Die Daten auf diesem PC bleiben erhalten.'),
      h('div', { class: 'pg-settings-grid' },
        h('label', { class: 'pg-settings-field' }, h('span', { class: 'pg-settings-field__label' }, 'Adresse des Servers'), url),
        h('label', { class: 'pg-settings-field' }, h('span', { class: 'pg-settings-field__label' }, 'Kopplungscode'), code),
        h('label', { class: 'pg-settings-field' }, h('span', { class: 'pg-settings-field__label' }, 'oder Agent-Token'), token)),
      h('p', { class: 'muted' }, 'Den Kopplungscode zeigt der Server unter Einstellungen → Server-Modul → Agenten koppeln.'),
      h('div', { class: 'row' }, findBtn), found,
      h('div', { class: 'row' }, checkBtn, goBtn), msg);
  }

  function agentView(st) {
    const up = st.upload || {};
    const sum = sumProgress(up.progress);
    const msg = h('p', { class: 'muted', role: 'status', 'aria-live': 'polite' });
    const serverUrl = st.upstream && st.upstream.url;
    const lines = [
      h('p', null, 'Dieser PC meldet als Agent an ',
        serverUrl ? h('a', { href: serverUrl, target: '_blank', rel: 'noopener' }, serverUrl) : 'den Heimnetz-Server',
        '. Übersicht, Störungen und Benachrichtigungen kommen jetzt vom Server.'),
      h('p', { class: 'muted' }, `Hochladen der Historie: ${UPLOAD_LABEL[up.state] || up.state}`
        + (sum.total ? ` · ${sum.imported} von ${sum.total} Einträgen übernommen` : '')
        + (sum.remaining ? `, ${sum.remaining} offen` : '')
        + (up.finished_ts ? ` · abgeschlossen ${fmtDateTime(up.finished_ts * 1000)}` : '')),
    ];
    if (up.error) lines.push(h('p', { class: 'pg-settings-role__error' }, up.error));
    const actions = [];
    if (up.state === 'failed' || up.state === 'pending') {
      actions.push(h('button', { type: 'button', class: 'btn', onclick: async () => {
        const r = await act('/api/v2/role/upload/retry', {}, msg); if (r) render(r);
      } }, 'Erneut hochladen'));
    }
    actions.push(h('button', { type: 'button', class: 'btn btn--flat', onclick: async () => {
      const r = await act('/api/v2/role/standalone', {}, msg); if (r) render(r);
    } }, 'Wieder selbst auswerten'));
    return h('div', { class: 'pg-settings-role' }, lines, h('div', { class: 'row' }, actions), msg);
  }

  async function serverView() {
    let rows = [];
    try { rows = await admin.get('/api/v2/migration/imports'); } catch { rows = []; }
    const intro = h('p', { class: 'muted pg-settings-card__text' },
      'Dieser PC ist der Heimnetz-Server. Ein PC, der bisher allein gemessen hat, kann hier unter „Rollenwechsel“ seine Historie hochladen.');
    if (!rows || !rows.length) return h('div', null, intro, createEmpty({ icon: 'empty', compact: true, title: 'Noch keine Historie übernommen' }).el);
    return h('div', null, intro, h('ul', { class: 'pg-settings-role__list' }, rows.map(r => {
      const n = Object.values(r.tables || {}).reduce((a, t) => a + (t.imported || 0), 0);
      return h('li', null, `${r.source_name || r.source_id}: ${n} Einträge`
        + (r.finished_ts ? `, abgeschlossen ${fmtDateTime(r.finished_ts * 1000)}` : ', läuft noch'));
    })));
  }

  async function render(st) {
    if (disposed) return;
    if (st.role === 'agent') {
      const up = st.upload || {};
      card.update({ status: { level: UPLOAD_LEVEL[up.state] || 'unknown', label: `Agent · ${UPLOAD_LABEL[up.state] || up.state}` } });
      card.setBody(agentView(st));
      if (up.state === 'running' || up.state === 'pending') schedule(5000);
    } else if (st.server_module_enabled) {
      card.update({ status: { level: 'ok', label: 'Heimnetz-Server' } });
      card.setBody(await serverView());
    } else {
      card.update({ status: { level: 'unknown', label: 'wertet selbst aus' } });
      card.setBody(standaloneForm());
    }
  }

  async function load() {
    try { render(await admin.get('/api/v2/role')); } catch (e) {
      card.setBody(createEmpty({ icon: 'error', compact: true, title: 'Nicht geladen', text: e.message }).el);
    }
  }
  load();
  card.dispose = () => { disposed = true; clearTimeout(timer); };
  return card;
}
