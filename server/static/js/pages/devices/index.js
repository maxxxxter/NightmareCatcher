// Seite „Geräte“ (P7): client-zentrierte Sicht.
//   #/devices          Liste aller Endgeräte mit Filter, Suche, Sortierung
//   #/devices/<mac>    Detail: Kopfdaten, p50/p95/p99, Latenz-Verteilung, WLAN-Signal
//                      bzw. Anschluss, AP-/BSSID-Wechsel, Ereignisse
// Quellen: GET /api/v2/clients, GET /api/v2/clients/{mac}?range= (docs/api-v2.md 5.5).
import { h, replace, uid } from '../../core/dom.js';
import { pageHeader } from '../../core/page.js';
import { buildHash } from '../../core/router.js';
import {
  fmtMs, fmtDbm, fmtRelative, fmtDateTime, fmtNumber, fmtPercent,
  severityLevel, levelLabel, toDate, RANGES, RANGE_LABELS, DASH,
} from '../../core/format.js';
import {
  createCard, createChip, createMetric, createChart, createTable, createEventList, createEmpty,
} from '../../components/index.js';
import { createHistogram } from './histogram.js';

// ---------- Stil der Seite einmalig laden ----------
const CSS_HREF = new URL('./devices.css', import.meta.url).href;
function ensureCss() {
  if (!document.querySelector('link[data-pg="devices"]')) {
    document.head.append(h('link', { rel: 'stylesheet', href: CSS_HREF, 'data-pg': 'devices' }));
  }
}

// ---------- Fachliche Hilfen ----------
const RANK = { error: 3, warning: 2, unknown: 1, info: 1, ok: 0 };
const levelOf = c => (c && c.level ? severityLevel(c.level) : 'unknown');
const displayName = c => c.name || c.mac || DASH;
const isUnknown = c => c.is_known === false;
const isNew = c => c.first_seen != null && c.last_seen != null && (c.last_seen - c.first_seen) < 86400;
const isSpotlight = c => isUnknown(c) || isNew(c);

/** MAC für den API-Pfad: kodiert, Doppelpunkte bleiben stehen. */
export const macPath = mac => encodeURIComponent(mac).replace(/%3A/gi, ':');

function bandLabel(b) {
  if (b == null || b === '') return null;
  const s = String(b).replace('.', ',');
  return /ghz/i.test(s) ? s : `${s} GHz`;
}

/** Signalstufe: ab −67 dBm gut, ab −75 dBm mäßig, darunter schwach. */
function rssiLevel(v) {
  if (v == null || !isFinite(v)) return 'unknown';
  if (v >= -67) return 'ok';
  if (v >= -75) return 'warning';
  return 'error';
}
const RSSI_LABEL = { ok: 'Gutes Signal', warning: 'Mäßiges Signal', error: 'Schwaches Signal', unknown: 'Kein Signalwert' };
function rssiBars(v) {
  if (v == null || !isFinite(v)) return 0;
  if (v >= -60) return 4; if (v >= -67) return 3; if (v >= -75) return 2; return 1;
}

/** Latenzstufe p95: unter 50 ms ok, unter 100 ms auffällig. */
function latLevel(v) {
  if (v == null || !isFinite(v)) return 'unknown';
  if (v < 50) return 'ok';
  if (v < 100) return 'warning';
  return 'error';
}
function lossLevel(v) {
  if (v == null || !isFinite(v)) return 'unknown';
  if (v < 1) return 'ok';
  if (v < 3) return 'warning';
  return 'error';
}

function connectionText(c) {
  if (c.is_wired) {
    const port = c.switch_port != null ? `Port ${c.switch_port}` : null;
    return [c.switch_name || (c.switch_mac ? c.switch_mac : 'Kabel'), port].filter(Boolean).join(' · ');
  }
  return [c.ap_name || c.ap_mac || 'WLAN', bandLabel(c.band)].filter(Boolean).join(' · ');
}

function errorEmpty(err, what) {
  if (!err) return null;
  if (err.notImplemented) {
    return createEmpty({ icon: 'soon', title: 'Daten kommen, sobald der Server sie liefert', text: `${what} ist auf dem Server noch nicht eingerichtet.` });
  }
  if (err.status === 0) return createEmpty({ icon: 'offline', title: 'Server nicht erreichbar', text: 'Die Anzeige versucht es weiter.' });
  if (err.status === 404) return createEmpty({ icon: 'empty', title: 'Gerät nicht gefunden', text: 'Zu dieser MAC-Adresse liegen keine Daten vor.' });
  return createEmpty({ icon: 'error', title: `${what} konnte nicht geladen werden`, text: err.message || '' });
}

function signalGlyph(v) {
  const n = rssiBars(v);
  const lvl = rssiLevel(v);
  return h('span', { class: `pg-devices-sig pg-devices-sig--${lvl}`, 'aria-hidden': 'true' },
    [1, 2, 3, 4].map(i => h('span', { class: i <= n ? 'is-on' : null })));
}

// ---------- Zustand der Seite ----------
const FILTERS = [
  { id: 'all', label: 'Alle', test: () => true },
  { id: 'problems', label: 'Probleme', test: c => RANK[levelOf(c)] >= 2 },
  { id: 'wifi', label: 'WLAN', test: c => !c.is_wired },
  { id: 'wired', label: 'Kabel', test: c => !!c.is_wired },
  { id: 'agents', label: 'Agenten', test: c => !!c.is_agent },
  { id: 'unknown', label: 'Unbekannt', test: isSpotlight },
];

const S = {
  el: null, ctx: null, view: null, mac: null,
  filter: 'all', query: '', floor: '',
  cleanups: [],
  list: null, detail: null,
  lastData: null, lastMeta: null,
};

function viewOf(ctx) {
  const mac = ctx.route.params[0];
  return mac ? { view: 'detail', mac: mac.toLowerCase() } : { view: 'list', mac: null };
}

function rangeOnly(ctx) {
  const q = {};
  if (ctx.route.query.range) q.range = ctx.route.query.range;
  return q;
}

/** Adresse behalten: Zeitraum und Etagenfilter (#/devices?floor=EG, Link aus der Übersicht). */
function queryKeep(ctx) {
  const q = rangeOnly(ctx);
  if (ctx.route.query.floor) q.floor = ctx.route.query.floor;
  return q;
}

function floorOf(ctx) { return String((ctx && ctx.route.query.floor) || '').trim(); }

// =====================================================================
// Liste
// =====================================================================
function buildList() {
  const L = { items: null, sig: '' };
  const m = {
    total: createMetric({ label: 'Geräte', value: null, size: 'sm' }),
    problems: createMetric({ label: 'Mit Problem', value: null, size: 'sm' }),
    spotlight: createMetric({ label: 'Neu / unbekannt', value: null, size: 'sm' }),
    agents: createMetric({ label: 'Mit Agent', value: null, size: 'sm' }),
  };
  const summary = createCard({ title: 'Überblick', body: h('div', { class: 'metrics pg-devices-summary' }, Object.values(m).map(x => x.el)) });

  const searchId = uid('pg-devices-search');
  const search = h('input', {
    id: searchId, type: 'search', class: 'pg-devices-search', placeholder: 'Name, IP oder MAC',
    autocomplete: 'off', spellcheck: 'false', value: S.query,
    oninput: (e) => { S.query = e.target.value; renderRows(); },
  });
  const filterBtns = FILTERS.map(f => h('button', {
    type: 'button', class: 'range__btn pg-devices-filter', 'data-filter': f.id,
    onclick: () => { S.filter = f.id; renderFilters(); renderRows(); },
  }));
  const floorChip = S.floor ? h('button', {
    type: 'button', class: 'pg-devices-floor', title: 'Etagenfilter aufheben',
    'aria-label': `Etagenfilter ${S.floor} aufheben`,
    onclick: () => S.ctx.setQuery({ floor: null }),
  }, `Etage: ${S.floor}`, h('span', { 'aria-hidden': 'true' }, ' ✕')) : null;
  const toolbar = h('div', { class: 'pg-devices-toolbar' },
    h('div', { class: 'range pg-devices-filters', role: 'group', 'aria-label': 'Geräte filtern' }, filterBtns),
    floorChip,
    h('label', { class: 'sr-only', for: searchId }, 'Geräte durchsuchen'),
    search);
  const live = h('div', { class: 'sr-only', 'aria-live': 'polite' });

  const table = createTable({
    rowKey: 'mac',
    maxHeight: null,
    caption: 'Endgeräte, Zeile öffnet die Detailansicht',
    sort: { key: 'level', dir: 'desc' },
    empty: 'Keine Geräte passen zu Filter und Suche.',
    onRowClick: r => S.ctx.navigate('devices', [r.mac], queryKeep(S.ctx)),
    columns: [
      { key: 'level', label: 'Zustand', sortValue: r => RANK[levelOf(r)] * 10 + (isSpotlight(r) ? 1 : 0),
        format: (_, r) => createChip({ level: levelOf(r), label: levelLabel(levelOf(r)) }).el },
      { key: 'name', label: 'Name', sortValue: r => (r.name || `~${r.mac}`).toLowerCase(), format: (_, r) => nameCell(r) },
      { key: 'conn', label: 'Verbindung', sortValue: r => connectionText(r), format: (_, r) => connCell(r) },
      { key: 'floor', label: 'Etage', format: v => v || h('span', { class: 'muted' }, DASH) },
      { key: 'rssi', label: 'Signal', align: 'right', sortValue: r => (r.is_wired ? null : r.rssi), format: (v, r) => signalCell(v, r) },
      { key: 'latency_p95_ms', label: 'Latenz p95', align: 'right', format: v => latCell(v) },
      { key: 'last_seen', label: 'Zuletzt', align: 'right', sortValue: r => -(r.last_seen || 0),
        format: v => h('span', { class: 'muted nowrap', title: fmtDateTime(v) }, fmtRelative(v)) },
    ],
  });
  const listCard = createCard({ title: 'Endgeräte', body: [toolbar, live, h('div', { class: 'pg-devices-table' }, table.el)] });
  const stateBox = h('div');

  const el = h('div', { class: 'pg-devices' },
    pageHeader('Geräte', 'Jedes Endgerät im Blick'),
    h('div', { class: 'grid' },
      h('div', { class: 'span-12' }, summary.el),
      h('div', { class: 'span-12' }, stateBox, listCard.el)));

  function renderFilters() {
    const items = L.items || [];
    filterBtns.forEach((b, i) => {
      const f = FILTERS[i];
      const n = items.filter(f.test).filter(c => !S.floor || String(c.floor || '').toLowerCase() === S.floor.toLowerCase()).length;
      replace(b, f.label, L.items ? h('span', { class: 'pg-devices-filter__n' }, String(n)) : null);
      b.setAttribute('aria-pressed', String(S.filter === f.id));
      b.setAttribute('aria-label', `${f.label}${L.items ? ` (${n})` : ''}`);
    });
  }

  function filtered() {
    const f = FILTERS.find(x => x.id === S.filter) || FILTERS[0];
    const q = S.query.trim().toLowerCase();
    const fl = S.floor.toLowerCase();
    return (L.items || []).filter(f.test).filter(c => !fl || String(c.floor || '').toLowerCase() === fl).filter(c => !q
      || [c.name, c.ip, c.mac, c.ap_name, c.switch_name, c.floor].some(v => v && String(v).toLowerCase().includes(q))
      || (q.replace(/[^0-9a-f]/g, '').length >= 4 && (c.mac || '').replace(/[^0-9a-f]/g, '').includes(q.replace(/[^0-9a-f]/g, ''))));
  }

  function renderRows() {
    // Den Fokus hält die Tabelle selbst (keepFocus über data-key).
    const rows = filtered().sort((a, b) => displayName(a).localeCompare(displayName(b), 'de', { numeric: true }));
    table.update({ rows });
    live.textContent = L.items ? `${rows.length} von ${L.items.length} Geräten angezeigt` : '';
    listCard.update({ subtitle: L.items ? `${rows.length} von ${L.items.length}` : '' });
  }

  function setItems(items) {
    L.items = items;
    const n = items.length;
    const probs = items.filter(c => RANK[levelOf(c)] >= 2);
    const errs = probs.filter(c => levelOf(c) === 'error').length;
    const wifi = items.filter(c => !c.is_wired).length;
    const spot = items.filter(isSpotlight).length;
    const agents = items.filter(c => c.is_agent).length;
    m.total.update({ value: n, hint: `${wifi} WLAN · ${n - wifi} Kabel` });
    m.problems.update({
      value: probs.length, percent: n ? (probs.length / n) * 100 : null,
      level: errs ? 'error' : (probs.length ? 'warning' : 'ok'),
      hint: probs.length ? `${errs} gestört · ${probs.length - errs} auffällig` : 'alles in Ordnung',
    });
    m.spotlight.update({ value: spot, level: spot ? 'warning' : null, hint: spot ? 'erstmals in den letzten 24 h oder nicht zugeordnet' : 'keine neuen Geräte' });
    m.agents.update({ value: agents, hint: n ? `${fmtPercent((agents / n) * 100)} der Geräte messen selbst` : '' });
    summary.update({ status: { level: errs ? 'error' : (probs.length ? 'warning' : 'ok'), label: probs.length ? `${probs.length} mit Problem` : 'Alles in Ordnung' } });
    renderFilters();
    renderRows();
  }

  renderFilters();
  replace(stateBox);
  table.update({ empty: 'Lade Geräte …' });

  return {
    el,
    update(data, meta) {
      const err = meta.errors && meta.errors.clients;
      const res = data.clients;
      if (err || !res) {
        const e = errorEmpty(err, 'Die Geräteliste');
        if (e) {
          listCard.update({ status: null });
          table.el.hidden = true; toolbar.hidden = true;
          replace(listCard.body, e.el);
          return;
        }
      }
      if (!res) return;
      if (!listCard.body.contains(table.el)) replace(listCard.body, toolbar, live, h('div', { class: 'pg-devices-table' }, table.el));
      table.el.hidden = false; toolbar.hidden = false;
      table.update({ empty: 'Keine Geräte passen zu Filter und Suche.' });
      const items = Array.isArray(res.items) ? res.items : (Array.isArray(res) ? res : []);
      // Nur neu zeichnen, wenn sich die Daten geändert haben; einmal je Minute trotzdem,
      // damit „zuletzt gesehen“ (relativ) mitläuft. Der Fokus bleibt so beim Poll stehen.
      const sig = `${Math.floor(Date.now() / 60000)}|${JSON.stringify(items)}`;
      if (sig === L.sig) return;
      L.sig = sig;
      setItems(items);
    },
    destroy() {},
  };
}

function nameCell(r) {
  const unknown = isUnknown(r); const fresh = isNew(r);
  const main = r.name
    ? h('span', { class: 'pg-devices-name__main' }, r.name)
    : h('span', { class: 'pg-devices-name__main pg-devices-mono' }, r.mac);
  const tags = [];
  if (unknown) tags.push(h('span', { class: 'pg-devices-tag pg-devices-tag--warn' }, 'unbekannt'));
  else if (fresh) tags.push(h('span', { class: 'pg-devices-tag pg-devices-tag--warn' }, 'neu'));
  if (r.is_agent) tags.push(h('span', { class: 'pg-devices-tag', title: 'Auf diesem Gerät läuft ein NightmareCatcher-Agent' }, 'Agent'));
  return h('div', { class: 'pg-devices-name' },
    h('div', { class: 'pg-devices-name__line' }, main, tags),
    h('div', { class: 'pg-devices-name__sub' },
      r.ip ? h('span', null, r.ip) : null,
      r.name ? h('span', { class: 'pg-devices-name__mac pg-devices-mono' }, r.mac) : (unknown ? h('span', { class: 'pg-devices-name__mac' }, 'neu im Netz, noch ohne Namen') : null)));
}

function connCell(r) {
  const kind = r.is_wired ? 'Kabel' : 'WLAN';
  return h('div', { class: 'pg-devices-conn' },
    h('span', { class: 'pg-devices-conn__kind' }, kind),
    h('span', null, connectionText(r)));
}

function signalCell(v, r) {
  if (r.is_wired) return h('span', { class: 'muted' }, DASH);
  if (v == null) return h('span', { class: 'muted' }, DASH);
  const lvl = rssiLevel(v);
  return h('span', { class: `pg-devices-sigcell pg-devices-lvl--${lvl}`, title: RSSI_LABEL[lvl] }, signalGlyph(v), fmtDbm(v));
}

function latCell(v) {
  if (v == null) return h('span', { class: 'muted', title: 'Keine eigenen Messungen (kein Agent)' }, DASH);
  return h('span', { class: `pg-devices-lvl--${latLevel(v)}` }, fmtMs(v));
}

// =====================================================================
// Detail
// =====================================================================
function buildDetail(mac) {
  const D = { mac, target: null, sigs: {}, charts: [], wired: null, data: null };
  const back = h('a', { class: 'pg-devices-back', href: buildHash('devices', [], queryKeep(S.ctx)) }, '← Alle Geräte');
  const head = h('div', { class: 'pg-devices-detailhead' }, back);
  const content = h('div', { class: 'pg-devices-detail' });
  const el = h('div', { class: 'pg-devices' }, head, content);

  // Platzhalter bis zur ersten Antwort
  replace(content, h('div', { class: 'grid' },
    h('div', { class: 'span-12' }, createCard({ title: mac, status: { level: 'unknown', label: 'Lade …' }, body: h('div', { class: 'skeleton', style: { height: '64px' } }) }).el)));

  let built = null;   // Karten nach der ersten Antwort

  function build(detail) {
    destroyCharts();
    const c = detail.client || {};
    const wired = !!c.is_wired;
    D.wired = wired;
    const cards = {};
    cards.head = createCard({});
    cards.metrics = createCard({ title: 'Latenz', subtitle: '' });
    cards.dist = createCard({ title: 'Latenz-Verteilung' });
    cards.events = createCard({ title: 'Ereignisse' });
    const evList = createEventList({ events: [], maxHeight: 380, empty: { title: 'Keine Ereignisse', text: 'Zu diesem Gerät ist im Zeitraum nichts aufgefallen.', icon: 'ok' } });
    cards.events.setBody(evList.el);

    const m = {
      p50: createMetric({ label: 'p50 · typisch', unit: 'ms', digits: 1 }),
      p95: createMetric({ label: 'p95 · fast immer', unit: 'ms', digits: 1 }),
      p99: createMetric({ label: 'p99 · Ausreißer', unit: 'ms', digits: 1 }),
      loss: createMetric({ label: 'Paketverlust', unit: '%', digits: 1 }),
    };
    const metricsGrid = h('div', { class: 'metrics' }, Object.values(m).map(x => x.el));
    const hist = createHistogram({ stat: {} });
    const tabs = h('div', { class: 'range pg-devices-tabs', role: 'tablist', 'aria-label': 'Messziel' });
    const histPanel = h('div', { role: 'tabpanel', class: 'pg-devices-histpanel' }, hist.el);
    cards.dist.setBody(histPanel);

    const grid = h('div', { class: 'grid pg-devices-grid' });
    const metricsWrap = h('div', { class: 'span-12' }, cards.metrics.el);
    grid.append(h('div', { class: 'span-12' }, cards.head.el), metricsWrap);
    let sig = null; let roam = null; let port = null;
    if (wired) {
      cards.port = createCard({ title: 'Anschluss' });
      port = h('dl', { class: 'pg-devices-facts pg-devices-facts--2' });
      cards.port.setBody(port);
      grid.append(h('div', { class: 'span-6' }, cards.dist.el),
        h('div', { class: 'span-6 stack' }, cards.port.el, cards.events.el));
    } else {
      cards.sig = createCard({ title: 'WLAN-Signal' });
      const rssiChart = createChart({
        series: [{ id: 'rssi', label: 'Signal', color: 'down', fill: 0.28, data: [] }],
        format: v => fmtDbm(v - 100), yMin: 0, yMax: 60, height: 170,
        limit: { value: 30 },
        empty: 'Keine Signalwerte im Zeitraum', ariaLabel: null,
      });
      const rateChart = createChart({
        title: 'Übertragungsrate',
        series: [{ id: 'rate', label: 'Übertragungsrate', color: 'up', fill: 0.18, data: [] }],
        format: v => `${fmtNumber(v)} Mbit/s`, height: 96, empty: 'Keine Übertragungsrate im Zeitraum',
      });
      D.charts.push(rssiChart, rateChart);
      sig = { rssiChart, rateChart, stats: h('dl', { class: 'pg-devices-sigstats' }), body: h('div', { class: 'pg-devices-sigbody' }) };
      replace(sig.body, sig.stats, rssiChart.el, h('div', { class: 'pg-devices-sighint' }, 'Gestrichelt: −70 dBm, darunter wird das Signal mäßig'), rateChart.el);
      cards.sig.setBody(sig.body);
      cards.roam = createCard({ title: 'AP- und BSSID-Wechsel' });
      roam = { timeline: h('div', { class: 'pg-devices-timeline', 'aria-hidden': 'true' }), list: h('ol', { class: 'pg-devices-roams', 'aria-label': 'Wechsel, neueste zuerst' }) };
      cards.roam.setBody(roam.timeline, roam.list);
      grid.append(h('div', { class: 'span-6' }, cards.dist.el), h('div', { class: 'span-6' }, cards.sig.el),
        h('div', { class: 'span-6' }, cards.roam.el), h('div', { class: 'span-6' }, cards.events.el));
    }
    replace(content, grid);
    built = { cards, m, metricsWrap, metricsGrid, hist, tabs, histPanel, evList, sig, roam, port };
  }

  function destroyCharts() { for (const ch of D.charts) { try { ch.destroy(); } catch { /* */ } } D.charts = []; }

  // ---------- Teilbereiche ----------
  function renderHead(c, detail) {
    const lvl = levelOf(c);
    const unknown = isUnknown(c); const fresh = isNew(c);
    const chips = [];
    if (unknown) chips.push(createChip({ level: 'warning', label: 'Unbekanntes Gerät', plain: true }).el);
    else if (fresh) chips.push(createChip({ level: 'warning', label: 'Neu', plain: true }).el);
    if (c.is_agent) chips.push(createChip({ level: 'info', label: 'Agent', plain: true }).el);
    built.cards.head.update({
      title: displayName(c),
      subtitle: c.is_wired ? 'Kabelgerät' : 'WLAN-Gerät',
      status: { level: lvl, label: levelLabel(lvl) },
      actions: chips,
    });
    const upMac = c.is_wired ? c.switch_mac : c.ap_mac;
    const netHref = buildHash('network', upMac ? [upMac] : [], rangeOnly(S.ctx));
    const via = c.is_wired
      ? [h('a', { href: netHref, title: 'Im Netzplan zeigen' }, c.switch_name || c.switch_mac || 'Switch'), c.switch_port != null ? ` · Port ${c.switch_port}` : '']
      : [h('a', { href: netHref, title: 'Im Netzplan zeigen' }, c.ap_name || c.ap_mac || 'Access Point'), c.band ? ` · ${bandLabel(c.band)}` : '',
        lastSample(detail) && lastSample(detail).channel != null ? ` · Kanal ${lastSample(detail).channel}` : ''];
    const facts = [
      ['IP-Adresse', c.ip || DASH, 'num'],
      ['MAC-Adresse', c.mac || mac, 'pg-devices-mono'],
      ['Verbunden mit', via],
      ['Etage', c.floor || DASH],
      ['Agent', c.is_agent ? 'Ja, misst selbst' : 'Nein'],
      ['Erstmals gesehen', h('span', { title: fmtDateTime(c.first_seen) }, fmtDateTime(c.first_seen))],
      ['Zuletzt gesehen', h('span', { title: fmtDateTime(c.last_seen) }, fmtRelative(c.last_seen))],
    ];
    const body = [h('dl', { class: 'pg-devices-facts' }, facts.map(([k, v, cls, wrap]) => h('div', { class: wrap || null }, h('dt', null, k), h('dd', { class: cls || null }, v))))];
    if (unknown) {
      body.unshift(h('div', { class: 'pg-devices-note', role: 'note' },
        h('strong', null, 'Unbekanntes Gerät. '),
        `Zum ersten Mal gesehen ${fmtDateTime(c.first_seen)} an ${connectionText(c)}. Ist es dir nicht bekannt, prüfe es im UniFi-Controller.`));
    }
    built.cards.head.setBody(...body);
  }

  function renderLatency(detail, err) {
    const lat = Array.isArray(detail.latency) ? detail.latency : [];
    const { cards, m, metricsWrap, metricsGrid, hist, tabs, histPanel } = built;
    metricsWrap.hidden = !lat.length;
    if (!lat.length) {
      const c = detail.client || {};
      const msg = c.is_agent
        ? { icon: 'soon', title: 'Noch keine Messungen', text: 'Der Agent hat im Zeitraum keine Latenzwerte geliefert.' }
        : { icon: 'empty', title: 'Keine eigenen Messungen', text: 'Latenz misst NightmareCatcher nur auf Geräten mit Agent.' };
      cards.dist.update({ subtitle: '', actions: [] });
      cards.dist.setBody(createEmpty({ ...msg, compact: true }).el);
      return;
    }
    if (!lat.some(s => s.target === D.target)) {
      D.target = (lat.find(s => /internet/i.test(s.target || '')) || lat[0]).target;
    }
    // Kennzahlen: Ziel Internet (oder das erste)
    const main = lat.find(s => /internet/i.test(s.target || '')) || lat[0];
    const pct = v => (v == null ? null : Math.min(100, (v / 200) * 100));
    m.p50.update({ value: main.p50_ms, percent: pct(main.p50_ms), level: latLevel(main.p50_ms) });
    m.p95.update({ value: main.p95_ms, percent: pct(main.p95_ms), level: latLevel(main.p95_ms) });
    m.p99.update({ value: main.p99_ms, percent: pct(main.p99_ms), level: latLevel(main.p99_ms / 2) });
    m.loss.update({ value: main.loss_percent, percent: main.loss_percent == null ? null : Math.min(100, main.loss_percent * 20), level: lossLevel(main.loss_percent), hint: `${fmtNumber(main.count)} Messungen` });
    const worst = [latLevel(main.p95_ms), lossLevel(main.loss_percent)].sort((a, b) => RANK[b] - RANK[a])[0];
    cards.metrics.update({
      title: `Latenz zu ${main.target || 'Ziel'}`,
      subtitle: RANGE_LABELS[detail.range] || detail.range || '',
      status: { level: worst, label: worst === 'ok' ? 'Unauffällig' : (worst === 'error' ? 'Gestört' : 'Erhöht') },
    });
    if (!cards.metrics.body.contains(metricsGrid)) cards.metrics.setBody(metricsGrid);

    // Verteilung mit Zielwahl
    const targets = lat.map(s => s.target);
    const tabSig = targets.join('|');
    if (tabs.dataset.sig !== tabSig) {
      tabs.dataset.sig = tabSig;
      replace(tabs, targets.map(t => h('button', {
        type: 'button', class: 'range__btn', role: 'tab', 'data-target': t,
        onclick: () => { D.target = t; renderLatency(D.data, null); },
        onkeydown: (e) => {
          const btns = [...tabs.querySelectorAll('[role="tab"]')];
          const i = btns.indexOf(e.currentTarget);
          let j = null;
          if (e.key === 'ArrowRight') j = (i + 1) % btns.length;
          else if (e.key === 'ArrowLeft') j = (i - 1 + btns.length) % btns.length;
          else if (e.key === 'Home') j = 0; else if (e.key === 'End') j = btns.length - 1;
          if (j == null) return;
          e.preventDefault(); btns[j].click(); btns[j].focus();
        },
      }, t)));
    }
    for (const b of tabs.querySelectorAll('[role="tab"]')) {
      const on = b.dataset.target === D.target;
      b.setAttribute('aria-selected', String(on));
      b.setAttribute('aria-pressed', String(on));
      b.tabIndex = on ? 0 : -1;
    }
    const stat = lat.find(s => s.target === D.target);
    hist.update({ stat });
    histPanel.setAttribute('aria-label', `Verteilung zu ${D.target}`);
    cards.dist.update({ subtitle: `${D.target} · ${RANGE_LABELS[detail.range] || detail.range || ''}`, actions: targets.length > 1 ? [tabs] : [] });
    if (!cards.dist.body.contains(histPanel)) cards.dist.setBody(histPanel);
  }

  function renderSignal(detail) {
    const { sig, cards } = built;
    const c = detail.client || {};
    const samples = (detail.samples || []).filter(s => s && s.ts != null).sort((a, b) => a.ts - b.ts);
    const last = samples.length ? samples[samples.length - 1] : null;
    const rssiNow = c.rssi ?? (last && last.rssi);
    const lvl = rssiLevel(rssiNow);
    const span = RANGES[detail.range] || null;
    const xTo = last ? last.ts : null;
    const xFrom = xTo && span ? xTo - span : (samples.length ? samples[0].ts : null);
    cards.sig.update({
      subtitle: [bandLabel(last ? last.band : c.band), last && last.channel != null ? `Kanal ${last.channel}` : null].filter(Boolean).join(' · '),
      status: { level: lvl, label: RSSI_LABEL[lvl] },
    });
    if (!samples.length) {
      cards.sig.setBody(createEmpty({ icon: 'empty', compact: true, title: 'Keine Signalwerte', text: rssiNow != null ? `Aktuell ${fmtDbm(rssiNow)}. Ein Verlauf entsteht, sobald Messwerte vorliegen.` : 'Für dieses Gerät liegen im Zeitraum keine Signalwerte vor.' }).el);
      return;
    }
    if (!cards.sig.body.contains(sig.body)) cards.sig.setBody(sig.body);
    const rssiVals = samples.map(s => s.rssi).filter(v => v != null && isFinite(v));
    const rates = samples.map(s => s.tx_rate_mbps).filter(v => v != null && isFinite(v));
    const avg = a => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : null);
    const stat = (k, v, lv) => h('div', null, h('dt', null, k), h('dd', { class: `num${lv ? ` pg-devices-lvl--${lv}` : ''}` }, v));
    replace(sig.stats,
      stat('Aktuell', fmtDbm(rssiNow), lvl),
      stat('Mittel', fmtDbm(avg(rssiVals) == null ? null : Math.round(avg(rssiVals))), rssiLevel(avg(rssiVals) == null ? null : Math.round(avg(rssiVals)))),
      stat('Schwächster', fmtDbm(rssiVals.length ? Math.min(...rssiVals) : null), rssiLevel(rssiVals.length ? Math.min(...rssiVals) : null)),
      stat('Rate', rates.length ? `${fmtNumber(rates[rates.length - 1])} Mbit/s` : DASH),
      stat('Quelle', [...new Set(samples.map(s => (s.source === 'agent' ? 'Agent' : 'UniFi')))].join(' + ')));
    const yMax = 60; // −40 dBm
    sig.rssiChart.update({
      series: [{ id: 'rssi', label: 'Signal', color: 'down', fill: 0.28, data: samples.map(s => [s.ts, s.rssi == null ? null : Math.max(0, Math.min(yMax, s.rssi + 100))]) }],
      xFrom, xTo, ariaLabel: `Signalverlauf, aktuell ${fmtDbm(rssiNow)}, schwächster Wert ${fmtDbm(Math.min(...rssiVals))}`,
    });
    sig.rateChart.update({
      series: [{ id: 'rate', label: 'Übertragungsrate', color: 'up', fill: 0.18, data: samples.map(s => [s.ts, s.tx_rate_mbps ?? null]) }],
      xFrom, xTo,
    });
    sig.rateChart.el.hidden = !rates.length;
    renderRoams(detail, samples, xFrom, xTo);
  }

  function renderRoams(detail, samples, xFrom, xTo) {
    const { roam, cards } = built;
    const items = [];
    for (const r of detail.roams || []) items.push({ ts: r.ts, kind: 'ap', text: `${r.from_ap || '?'} → ${r.to_ap || '?'}`, extra: [] });
    // BSSID-Wechsel aus den Samples; liegt einer nah an einem AP-Wechsel, gehört er dazu
    const step = samples.length > 1 ? (samples[samples.length - 1].ts - samples[0].ts) / (samples.length - 1) : 900;
    let nBssid = 0;
    for (let i = 1; i < samples.length; i++) {
      const a = samples[i - 1], b = samples[i];
      if (!(a.bssid && b.bssid && a.bssid !== b.bssid)) continue;
      nBssid += 1;
      const extra = [`BSSID ${a.bssid} → ${b.bssid}`];
      if (a.band !== b.band && b.band) extra.push(`${bandLabel(a.band) || '?'} → ${bandLabel(b.band)}`);
      if (a.channel !== b.channel && b.channel != null) extra.push(`Kanal ${a.channel ?? '?'} → ${b.channel}`);
      const near = items.find(x => x.kind === 'ap' && !x.bssid && Math.abs(x.ts - b.ts) <= Math.max(step, 60) * 1.5);
      if (near) { near.bssid = true; near.extra.push(...extra); } else {
        items.push({ ts: b.ts, kind: 'bssid', text: 'Gleicher AP, andere Funkzelle', extra });
      }
    }
    items.sort((x, y) => y.ts - x.ts);
    const nAp = items.filter(i => i.kind === 'ap').length;
    const nB = nBssid;
    cards.roam.update({
      subtitle: `${nAp} AP-Wechsel · ${nB} BSSID-Wechsel`,
      status: nAp >= 6 ? { level: 'warning', label: 'Häufige Wechsel' } : null,
    });
    if (!items.length) {
      roam.timeline.hidden = true;
      replace(roam.list, h('li', null, createEmpty({ icon: 'ok', compact: true, title: 'Keine Wechsel', text: 'Das Gerät blieb im Zeitraum am selben Access Point.' }).el));
      return;
    }
    // Zeitleiste mit Marken
    roam.timeline.hidden = !(xFrom && xTo && xTo > xFrom);
    if (!roam.timeline.hidden) {
      const pos = ts => `${Math.max(0, Math.min(100, ((ts - xFrom) / (xTo - xFrom)) * 100))}%`;
      replace(roam.timeline,
        h('div', { class: 'pg-devices-timeline__track' },
          items.map(i => h('span', { class: `pg-devices-timeline__mark pg-devices-timeline__mark--${i.kind}`, style: { left: pos(i.ts) } }))),
        h('div', { class: 'pg-devices-timeline__axis' }, h('span', null, fmtDateTime(xFrom)), h('span', null, fmtDateTime(xTo))),
        h('div', { class: 'pg-devices-timeline__legend' },
          h('span', null, h('i', { class: 'pg-devices-timeline__key pg-devices-timeline__key--ap' }), 'AP-Wechsel'),
          h('span', null, h('i', { class: 'pg-devices-timeline__key pg-devices-timeline__key--bssid' }), 'BSSID-Wechsel')));
    }
    replace(roam.list, items.map(i => h('li', { class: 'pg-devices-roam' },
      h('time', { class: 'pg-devices-roam__time', datetime: toDate(i.ts).toISOString() }, fmtDateTime(i.ts)),
      h('span', { class: `pg-devices-tag${i.kind === 'ap' ? ' pg-devices-tag--ap' : ''}` }, i.kind === 'ap' ? 'AP' : 'BSSID'),
      h('span', { class: 'pg-devices-roam__text' }, i.text),
      i.extra.length ? h('span', { class: 'pg-devices-roam__extra pg-devices-mono' }, i.extra.join(' · ')) : null)));
  }

  function renderPort(detail) {
    const c = detail.client || {};
    const lat = Array.isArray(detail.latency) ? detail.latency : [];
    const gw = lat.find(s => /gateway|router/i.test(s.target || ''));
    const netHref = buildHash('network', c.switch_mac ? [c.switch_mac] : [], rangeOnly(S.ctx));
    const fact = (k, v, cls) => h('div', null, h('dt', null, k), h('dd', { class: cls || null }, v));
    built.cards.port.update({ subtitle: c.floor || '', status: c.switch_name || c.switch_mac ? { level: 'ok', label: 'Verbunden' } : { level: 'unknown', label: 'Unbekannt' } });
    replace(built.port,
      fact('Switch', h('a', { href: netHref, title: 'Im Netzplan zeigen' }, c.switch_name || c.switch_mac || DASH)),
      fact('Port', c.switch_port != null ? String(c.switch_port) : DASH, 'num'),
      fact('Switch-MAC', c.switch_mac || DASH, 'pg-devices-mono'),
      fact('Latenz zum Gateway p95', gw ? h('span', { class: `pg-devices-lvl--${latLevel(gw.p95_ms)}` }, fmtMs(gw.p95_ms)) : DASH, 'num'));
  }

  function lastSample(detail) {
    const s = (detail.samples || []);
    return s.length ? s.reduce((a, b) => (b.ts > a.ts ? b : a)) : null;
  }

  function showError(e) {
    destroyCharts();
    built = null; D.sigs = {};
    replace(content, h('div', { class: 'grid' },
      h('div', { class: 'span-12' }, createCard({ title: mac, status: { level: 'unknown', label: levelLabel('unknown') }, body: e.el }).el)));
  }

  return {
    el,
    update(data, meta) {
      const err = meta.errors && meta.errors.detail;
      const detail = data.detail;
      if (!detail || !detail.client) {
        // Ersatz: Kopfdaten aus der Liste, falls Detail fehlt
        const e = errorEmpty(err, 'Die Gerätedetails') || (detail || data.clients ? createEmpty({ icon: 'empty', title: 'Gerät nicht gefunden', text: 'Zu dieser MAC-Adresse liegen keine Daten vor.' }) : null);
        if (e) {
          const missing = (err && err.status === 404) || (!err && (detail || data.clients));
          document.title = `${missing ? 'Gerät nicht gefunden · ' : ''}Geräte · NightmareCatcher`;
          showError(e);
        }
        return;
      }
      D.data = detail;
      const wired = !!detail.client.is_wired;
      if (!built || D.wired !== wired) { build(detail); D.sigs = {}; }
      const sigOf = v => JSON.stringify(v ?? null);
      const parts = {
        head: sigOf([detail.client, lastSample(detail) && lastSample(detail).channel, Math.floor(Date.now() / 30000)]),
        lat: sigOf([detail.latency, detail.range]),
        sig: sigOf([detail.samples, detail.roams, detail.client.rssi, detail.range]),
        ev: sigOf(detail.events),
      };
      if (D.sigs.head !== parts.head) renderHead(detail.client, detail);
      if (D.sigs.lat !== parts.lat) renderLatency(detail, err);
      if (wired) { if (D.sigs.sig !== parts.head) renderPort(detail); } else if (D.sigs.sig !== parts.sig) renderSignal(detail);
      if (D.sigs.ev !== parts.ev) {
        const evs = (detail.events || []).slice().sort((a, b) => b.ts - a.ts);
        built.evList.update({ events: evs });
        built.cards.events.update({ subtitle: evs.length ? `${evs.length} im Zeitraum` : '' });
      }
      D.sigs = { ...parts, sig: wired ? parts.head : parts.sig };
      document.title = `${displayName(detail.client)} · Geräte · NightmareCatcher`;
    },
    destroy() { destroyCharts(); },
  };
}

// =====================================================================
// Seitenmodul
// =====================================================================
function render() {
  if (S.list) { S.list.destroy(); S.list = null; }
  if (S.detail) { S.detail.destroy(); S.detail = null; }
  const v = viewOf(S.ctx);
  S.view = v.view; S.mac = v.mac; S.floor = floorOf(S.ctx);
  // Titel bei jedem Wechsel zurücksetzen; die Detailansicht setzt den Gerätenamen nach dem Laden.
  document.title = 'Geräte · NightmareCatcher';
  if (v.view === 'detail') { S.detail = buildDetail(v.mac); replace(S.el, S.detail.el); } else {
    S.list = buildList(); replace(S.el, S.list.el);
  }
  window.scrollTo(0, 0);
}

export default {
  title: 'Geräte',
  ranges: true,
  fixtures: 'devices',

  sources(ctx) {
    const src = { clients: '/api/v2/clients' };
    const mac = ctx.route.params[0];
    if (mac) src.detail = `/api/v2/clients/${macPath(mac.toLowerCase())}?range=${encodeURIComponent(ctx.range)}`;
    return src;
  },

  mount(el, ctx) {
    ensureCss();
    S.el = h('div', { class: 'pg-devices-root' });
    el.append(S.el);
    S.ctx = ctx;
    render();
  },

  route(ctx) {
    const v = viewOf(ctx);
    const changed = v.view !== S.view || v.mac !== S.mac || (v.view === 'list' && floorOf(ctx) !== S.floor);
    S.ctx = ctx;
    if (changed) { render(); if (S.lastData && S.view === 'list' && S.list) S.list.update(S.lastData, S.lastMeta); }
  },

  update(data, meta, ctx) {
    S.ctx = ctx || S.ctx;
    S.lastData = data; S.lastMeta = meta;
    if (S.view === 'detail' && S.detail) S.detail.update(data, meta);
    else if (S.list) S.list.update(data, meta);
  },

  unmount() {
    if (S.list) S.list.destroy();
    if (S.detail) S.detail.destroy();
    for (const fn of S.cleanups) { try { fn(); } catch { /* */ } }
    Object.assign(S, { el: null, ctx: null, view: null, mac: null, list: null, detail: null, cleanups: [], lastData: null, lastMeta: null });
  },
};
