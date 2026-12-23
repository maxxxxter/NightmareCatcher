// Seite „Netz“ (P7): Netzplan mit Auslastungsfarben, Tachos für den internen Verkehr,
// Port-Ansicht je Switch/AP und Tabelle der UniFi-Geräte. Konzept Abschnitt 2 Punkt 4
// und Abschnitt 10. Adresse: #/network oder #/network/<mac> (Gerät gewählt).
import { h, replace, svg } from '../../core/dom.js';
import { pageHeader } from '../../core/page.js';
import {
  fmtBps, fmtNumber, fmtPercent, fmtDuration, deviceTypeLabel, isStale, severityLevel, levelLabel, DASH,
} from '../../core/format.js';
import {
  createCard, createChart, createChip, createEmpty, createGauge, createMetric, createTable,
} from '../../components/index.js';
import { createTopology, isInfra, nodeLevel, typeLabel, utilLevel, WARN_PCT, CRIT_PCT } from './topology.js';

const CSS_ID = 'pg-network-css';
const GATEWAY_TYPES = new Set(['ugw', 'udm', 'uxg', 'gateway']);

/** MAC für den API-Pfad: Doppelpunkte bleiben stehen (sonst finden die Beispieldaten nichts). */
function macPath(mac) { return encodeURIComponent(mac).replace(/%3A/gi, ':'); }
function same(a, b) { return a != null && b != null && String(a).toLowerCase() === String(b).toLowerCase(); }

/** Link-Geschwindigkeit kurz: „1 Gbit/s“, „100 Mbit/s“, „2,5 Gbit/s“. */
function fmtLink(mbps) {
  if (!mbps) return null;
  if (mbps >= 1000) return `${fmtNumber(mbps / 1000, mbps % 1000 ? 1 : 0)} Gbit/s`;
  return `${fmtNumber(mbps)} Mbit/s`;
}

function gaugeData(item) {
  return {
    utilizationPct: item ? item.utilization_pct : null,
    rxBps: item ? item.rx_bps : null,
    txBps: item ? item.tx_bps : null,
    linkMbps: item ? item.link_mbps : null,
    // „unknown“ bleibt erhalten: mit Werten zeigt der Tacho „veraltet“ (grau) statt Schwellenfarbe.
    level: item && item.level ? item.level : null,
  };
}

function itemLevel(item) {
  if (!item || isStale(item)) return 'unknown';
  const l = severityLevel(item.level);
  return l !== 'unknown' && l !== 'info' ? l : utilLevel(item.utilization_pct);
}

function errorOf(meta, key) { return meta && meta.errors ? meta.errors[key] : null; }

function emptyFor(err, { soonTitle, soonText, failTitle = 'Keine Daten', failText }) {
  if (err && err.notImplemented) return createEmpty({ icon: 'soon', title: soonTitle, text: soonText }).el;
  if (err && err.unauthorized) return createEmpty({ icon: 'offline', title: 'Anmeldung nötig', text: 'Für diese Daten ist eine Anmeldung nötig.' }).el;
  if (err && err.status === 0) return createEmpty({ icon: 'offline', title: 'Server nicht erreichbar', text: 'Die Anzeige versucht es weiter.' }).el;
  return createEmpty({ icon: err ? 'error' : 'empty', title: failTitle, text: failText }).el;
}

function ensureCss() {
  if (document.getElementById(CSS_ID)) return;
  document.head.append(h('link', { id: CSS_ID, rel: 'stylesheet', href: new URL('./network.css', import.meta.url).href }));
}

// ---------------------------------------------------------------------------

let S = null;   // Zustand der gemounteten Seite

const MOBILE = window.matchMedia ? window.matchMedia('(max-width: 639px)') : null;
function gaugeSize() { return MOBILE && MOBILE.matches ? 's' : 'm'; }
function onMobileChange() {
  if (!S) return;
  for (const g of S.gauges.values()) g.gauge.configure({ size: gaugeSize() });
  S.sigs.gauges = null;
  renderGauges();
}

function freshState(el, ctx) {
  return {
    el, ctx,
    sel: ctx.route.params[0] || null,
    port: null,                 // gewählter Port (port_idx) im Detail, null = Uplink
    showClients: true,
    data: {}, meta: { errors: {} },
    sigs: {},                   // Signaturen, damit nur bei Änderungen neu gezeichnet wird
    gauges: new Map(),          // mac → { btn, gauge }
    detail: null,               // { mac, card, ... }
    topo: null, table: null,
    cards: {},
  };
}

function nodes() { return (S.data.topology && Array.isArray(S.data.topology.nodes)) ? S.data.topology.nodes : []; }
function uplinks() {
  const t = S.data.throughput;
  const items = t && Array.isArray(t.items) ? t.items : [];
  return items.filter(i => i.port_idx == null && !GATEWAY_TYPES.has(i.device_type));
}
function unifiList() { return Array.isArray(S.data.unifi) ? S.data.unifi : []; }
function findNode(id) { return nodes().find(n => same(n.id, id)) || null; }
function findUnifi(mac) { return unifiList().find(d => same(d.device_mac, mac)) || null; }

function select(mac) {
  if (same(mac, S.sel)) { S.ctx.navigate('network', [], S.ctx.route.query); return; }
  S.ctx.navigate('network', [mac], S.ctx.route.query);
}

// ---------- Netzplan ----------

function renderTopology() {
  const err = errorOf(S.meta, 'topology');
  const list = nodes();
  const sig = JSON.stringify([list, S.sel, S.showClients, err && err.status]);
  if (sig === S.sigs.topo) return;
  S.sigs.topo = sig;
  const card = S.cards.topo;
  const infra = list.filter(isInfra);
  const clients = list.filter(n => !isInfra(n));
  const bad = list.filter(n => ['warning', 'error'].includes(nodeLevel(n)));
  const worst = bad.some(n => nodeLevel(n) === 'error') ? 'error' : bad.length ? 'warning' : 'ok';
  card.update({
    subtitle: list.length ? `${infra.length} Geräte · ${clients.length} Clients` : '',
    status: list.length ? { level: worst, label: bad.length ? `${bad.length} auffällig` : 'Alles in Ordnung' } : null,
  });
  S.toggle.setAttribute('aria-pressed', String(S.showClients));
  S.toggle.hidden = !clients.length;
  if (!list.length) {
    S.cards.topo.setBody(emptyFor(err, {
      soonTitle: 'Netzplan kommt bald',
      soonText: 'Der Netzplan erscheint, sobald der UniFi-Collector Geräte und Clients liefert.',
      failTitle: err ? 'Netzplan nicht verfügbar' : 'Noch keine Geräte bekannt',
      failText: err ? 'Der Server liefert gerade keinen Netzplan.' : 'Sobald UniFi Geräte meldet, erscheinen sie hier.',
    }));
    S.topoMounted = false;
    return;
  }
  if (!S.topoMounted) { S.cards.topo.setBody(S.topoScroll); S.topoMounted = true; S.topo.observe(S.topoScroll); }
  S.topo.update({ nodes: list, selected: S.sel ? (findNode(S.sel) || {}).id || S.sel : null, showClients: S.showClients });
}

function legend() {
  const sw = (cls) => svg('svg', { class: 'pg-network-legend__swatch', viewBox: '0 0 24 10', 'aria-hidden': 'true' },
    svg('path', { d: 'M 1 5 L 23 5', class: `pg-network-link ${cls}`, 'stroke-width': 3 }));
  const item = (cls, text) => h('span', { class: 'pg-network-legend__item' }, sw(cls), text);
  return h('div', { class: 'pg-network-legend' },
    h('span', null, 'Linie = Uplink-Auslastung:'),
    item('pg-network-link--ok', `unter ${WARN_PCT} %`),
    item('pg-network-link--warning', `ab ${WARN_PCT} %`),
    item('pg-network-link--error', `ab ${CRIT_PCT} %`),
    item('pg-network-link--unknown', 'keine Daten'),
    item('pg-network-link--none pg-network-link--wifi', 'WLAN'),
    h('span', { class: 'pg-network-legend__hint' }, 'Switch oder AP anklicken: Ports und Verlauf'));
}

// ---------- Interner Verkehr (Tachos) ----------

function renderGauges() {
  const err = errorOf(S.meta, 'throughput');
  const t = S.data.throughput;
  const items = uplinks().slice().sort((a, b) => (b.utilization_pct ?? -1) - (a.utilization_pct ?? -1) || String(a.device_name).localeCompare(String(b.device_name), 'de'));
  const sig = JSON.stringify([items, S.sel, err && err.status, t && t.source]);
  if (sig === S.sigs.gauges) return;
  S.sigs.gauges = sig;
  const card = S.cards.gauges;

  if (!items.length) {
    S.gauges.clear();
    card.update({ subtitle: '', status: null });
    card.setBody(emptyFor(err, {
      soonTitle: 'Tachos kommen bald',
      soonText: 'Durchsatzdaten kommen, sobald der UniFi-Collector läuft.',
      failTitle: err ? 'Durchsatz nicht verfügbar' : 'Noch keine Durchsatzdaten',
      failText: err ? 'Der Server liefert gerade keine Durchsatzdaten.' : (t && t.source === 'none' ? 'UniFi liefert noch keine Raten für Switches und APs.' : 'Sobald UniFi Raten meldet, erscheinen hier die Tachos.'),
    }));
    return;
  }
  const levels = items.map(itemLevel);
  const nErr = levels.filter(l => l === 'error').length, nWarn = levels.filter(l => l === 'warning').length;
  const nStale = items.filter(isStale).length;
  card.update({
    subtitle: `${items.length} Uplinks · stärkste zuerst`,
    status: nErr ? { level: 'error', label: `${nErr} überlastet` } : nWarn ? { level: 'warning', label: `${nWarn} stark ausgelastet` }
      : nStale ? { level: 'unknown', label: nStale === items.length ? 'Daten veraltet' : `${nStale} veraltet`, title: 'Für diese Uplinks liegen nur alte Werte vor.' }
        : { level: 'ok', label: 'Genug Luft' },
  });

  const row = S.gaugeRow;
  if (!row.isConnected) card.setBody(row);
  const keep = new Set();
  const ordered = [];
  for (const it of items) {
    const key = String(it.device_mac).toLowerCase();
    keep.add(key);
    let g = S.gauges.get(key);
    if (!g) {
      const gauge = createGauge({ size: gaugeSize(), warnPct: WARN_PCT, critPct: CRIT_PCT });
      const btn = h('button', { type: 'button', class: 'pg-network-gauge', onclick: () => select(it.device_mac) }, gauge.el);
      g = { gauge, btn };
      S.gauges.set(key, g);
    }
    const node = findNode(it.device_mac);
    const floor = it.floor || (node && node.floor);
    g.gauge.configure({ label: it.device_name || it.device_mac, sublabel: [gaugeSize() === 's' ? null : 'Uplink', fmtLink(it.link_mbps), floor].filter(Boolean).join(' · ') });
    g.gauge.update(gaugeData(it));
    const isSel = same(it.device_mac, S.sel);
    g.btn.classList.toggle('is-selected', isSel);
    g.btn.setAttribute('aria-pressed', String(isSel));
    g.btn.title = `${it.device_name || it.device_mac}: Ports und Verlauf ${isSel ? 'schließen' : 'zeigen'}`;
    ordered.push(g.btn);
  }
  for (const [key, g] of S.gauges) if (!keep.has(key)) { g.gauge.destroy(); S.gauges.delete(key); }
  // Reihenfolge nur ändern, wenn nötig (Fokus bleibt erhalten)
  const current = Array.from(row.children);
  if (current.length !== ordered.length || current.some((c, i) => c !== ordered[i])) row.replaceChildren(...ordered);
}

// ---------- Gerät im Detail ----------

function destroyDetail() {
  if (!S.detail) return;
  const d = S.detail;
  if (d.chart) d.chart.destroy();
  if (d.gauge) d.gauge.destroy();
  for (const g of d.portGauges.values()) g.gauge.destroy();
  d.card.el.remove();
  S.detail = null;
}

function buildDetail(mac) {
  const close = h('button', { type: 'button', class: 'btn btn--flat', onclick: () => S.ctx.navigate('network', [], S.ctx.route.query), 'aria-label': 'Detailansicht schließen' }, 'Schließen ✕');
  const card = createCard({ title: mac, actions: [close] });
  card.el.classList.add('span-12', 'pg-network-detail');
  card.el.id = 'pg-network-detail';
  const gauge = createGauge({ size: 'l', warnPct: WARN_PCT, critPct: CRIT_PCT, label: 'Uplink' });
  const facts = h('div', { class: 'pg-network-detail__facts' });
  const side = h('div', { class: 'pg-network-detail__side' }, h('div', { class: 'pg-network-detail__gauge' }, gauge.el));
  const content = h('div', { class: 'pg-network-detail__content' });
  const main = h('div', { class: 'pg-network-detail__main' }, facts, content);
  const chartBox = h('div', { class: 'pg-network-detail__chart' });
  card.setBody(h('div', { class: 'pg-network-detail__grid' }, side, main), chartBox);
  S.detailSlot.append(card.el);
  S.detail = { mac, card, gauge, facts, main: content, chartBox, chart: null, portGauges: new Map(), portRow: null, sigs: {} };
}

function detailItems() {
  const d = S.data.port;
  const items = d && Array.isArray(d.items) ? d.items.filter(i => same(i.device_mac, S.sel)) : [];
  return { items, source: d && d.source, loaded: d !== undefined };
}

function renderDetail() {
  if (!S.sel) { destroyDetail(); S.detailSlot.hidden = true; return; }
  S.detailSlot.hidden = false;
  if (S.detail && !same(S.detail.mac, S.sel)) destroyDetail();
  if (!S.detail) buildDetail(S.sel);
  let D = S.detail;
  const node = findNode(S.sel);
  const dev = findUnifi(S.sel);
  const portErr = errorOf(S.meta, 'port');
  const { items, loaded } = detailItems();
  const uplinkFromList = uplinks().find(i => same(i.device_mac, S.sel)) || null;
  const uplink = items.find(i => i.port_idx == null) || uplinkFromList;

  // Unbekannte MAC (Adresse von Hand, Gerät inzwischen weg): klarer Hinweis statt leerer Karte.
  const notFound = !node && !dev && !uplink && portErr && portErr.status === 404;
  if (notFound) {
    if (!D.notFound) {
      D.notFound = true;
      if (D.chart) { D.chart.destroy(); D.chart = null; }
      D.card.update({ title: 'Gerät nicht gefunden', subtitle: S.sel, status: { level: 'unknown', label: 'unbekannt' } });
      D.card.setBody(createEmpty({
        icon: 'empty', title: 'Gerät nicht gefunden',
        text: `Zu ${S.sel} kennt der Server weder ein UniFi-Gerät noch Durchsatzwerte. Vielleicht ist die Adresse veraltet.`,
        action: { label: 'Schließen', onClick: () => S.ctx.navigate('network', [], S.ctx.route.query) },
      }).el);
    }
    return;
  }
  if (D.notFound) { destroyDetail(); buildDetail(S.sel); D = S.detail; }
  const ports = items.filter(i => i.port_idx != null).sort((a, b) => a.port_idx - b.port_idx);
  const type = node ? node.type : (dev ? ({ usw: 'switch', uap: 'ap' }[dev.device_type] || (GATEWAY_TYPES.has(dev.device_type) ? 'gateway' : 'unknown')) : (uplink ? ({ usw: 'switch', uap: 'ap' }[uplink.device_type] || 'unknown') : 'unknown'));
  const sig = JSON.stringify([S.sel, S.port, node, dev, items, uplinkFromList, loaded, portErr && portErr.status]);
  if (sig === D.sig) return;
  D.sig = sig;

  const name = (node && node.name) || (dev && dev.device_name) || (uplink && uplink.device_name) || S.sel;
  const model = (node && node.detail && node.detail.model) || (dev && dev.model);
  const floor = (node && node.floor) || (dev && dev.floor) || (uplink && uplink.floor);
  const lvl = uplink ? itemLevel(uplink) : (node ? nodeLevel(node) : 'unknown');
  D.card.update({
    title: name,
    subtitle: [type === 'ap' ? 'Access Point' : typeLabel(type), model, floor].filter(Boolean).join(' · '),
    status: uplink ? { level: lvl, label: isStale(uplink) ? 'Uplink: Daten veraltet' : uplink.utilization_pct != null ? `Uplink ${fmtNumber(uplink.utilization_pct)} %` : 'Uplink ohne Link-Angabe' }
      : node ? { level: lvl } : null,
  });

  // Uplink-Tacho groß
  D.gauge.configure({ label: 'Uplink', sublabel: [fmtLink(uplink && uplink.link_mbps), node && node.port != null ? `an Port ${node.port}` : null].filter(Boolean).join(' · ') || (uplink ? 'Link unbekannt' : 'keine Daten') });
  D.gauge.update(gaugeData(uplink));

  // Kennzahlen
  const facts = [];
  if (type === 'ap') {
    const cu = node && node.detail ? node.detail.channel_util_pct : null;
    facts.push(createMetric({ label: 'Kanalauslastung', value: cu, unit: '%', percent: cu, size: 'sm', hint: 'Funkkanal, alle Bänder' }).el);
    const sta = node && node.detail && node.detail.num_sta != null ? node.detail.num_sta : (dev ? dev.num_sta : null);
    facts.push(createMetric({ label: 'Clients', value: sta, size: 'sm' }).el);
  } else if (type === 'switch') {
    const up = node && node.detail ? node.detail.ports_up : null;
    const total = node && node.detail ? node.detail.ports_total : null;
    facts.push(createMetric({ label: 'Ports aktiv', value: up != null ? (total ? `${up} / ${total}` : up) : null, size: 'sm' }).el);
  } else if (type === 'gateway' && node && node.detail) {
    facts.push(createMetric({ label: 'CPU', value: node.detail.cpu, unit: '%', percent: node.detail.cpu, size: 'sm' }).el);
    facts.push(createMetric({ label: 'Speicher', value: node.detail.mem, unit: '%', percent: node.detail.mem, size: 'sm' }).el);
  }
  if (dev && dev.uptime != null) facts.push(createMetric({ label: 'Laufzeit', value: fmtDuration(dev.uptime), size: 'sm' }).el);
  if (uplink) facts.push(createMetric({ label: 'Link', value: fmtLink(uplink.link_mbps) || DASH, size: 'sm', hint: uplink.link_mbps ? null : 'ohne Link nur Rate' }).el);
  replace(D.facts, facts);

  // Hauptbereich: Ports (Switch), Clients (AP), Hinweis (Gateway)
  if (type === 'ap') renderApClients(D, node);
  else renderPorts(D, ports, { loaded, portErr, type });

  // Verlauf
  const chosen = S.port != null ? ports.find(p => p.port_idx === S.port) : null;
  const src = chosen || uplink;
  if (!src) {
    if (D.chart) { D.chart.destroy(); D.chart = null; }
    replace(D.chartBox, loaded || portErr ? emptyFor(portErr, {
      soonTitle: 'Verlauf kommt bald', soonText: 'Durchsatzdaten kommen, sobald der UniFi-Collector läuft.',
      failTitle: 'Kein Verlauf', failText: type === 'gateway' ? 'Für das Gateway zeigt NightmareCatcher keinen internen Durchsatz. WAN-Tachos liefert der Speed-Monitor.' : 'Für dieses Gerät liegen keine Durchsatzdaten vor.',
    }) : h('div', { class: 'skeleton pg-network-skeleton' }));
    return;
  }
  const hist = Array.isArray(src.history) ? src.history : [];
  const series = [
    { id: 'rx', label: '↓ empfangen', color: 'down', fill: 0.28, data: hist.map(p => [p.ts, p.rx_bps]) },
    { id: 'tx', label: '↑ gesendet', color: 'up', fill: 0.18, data: hist.map(p => [p.ts, p.tx_bps]) },
  ];
  const title = `Verlauf · ${chosen ? (chosen.port_name || `Port ${chosen.port_idx}`) : 'Uplink'}${src.link_mbps ? ` · Link ${fmtLink(src.link_mbps)}` : ''}`;
  // Link-Grenze nur zeigen, wenn die Werte in ihre Nähe kommen (sonst wird die Kurve flach)
  const peak = Math.max(0, ...hist.map(p => Math.max(p.rx_bps || 0, p.tx_bps || 0)));
  const limit = src.link_mbps && peak >= src.link_mbps * 1e6 * 0.5 ? { value: src.link_mbps * 1e6, label: `Link ${fmtLink(src.link_mbps)}` } : null;
  const chartProps = { series, title, format: fmtBps, height: 200, legend: true, limit, empty: 'Keine Werte im Zeitraum', ariaLabel: `${title}, empfangen und gesendet in Bit pro Sekunde` };
  if (!D.chart) { D.chart = createChart(chartProps); replace(D.chartBox, D.chart.el); }
  else D.chart.update(chartProps);
}

function portParts(p) {
  const raw = String(p.port_name || '');
  const [first, ...rest] = raw.split(' · ');
  const label = /^port\s*\d+/i.test(first) ? first : `Port ${p.port_idx}`;
  const peer = /^port\s*\d+/i.test(first) ? rest.join(' · ') : raw;
  return { label, peer };
}

function renderPorts(D, ports, { loaded, portErr, type }) {
  if (!ports.length) {
    D.portGauges.clear(); D.portRow = null;
    let body;
    if (!loaded && !portErr) body = h('div', { class: 'skeleton pg-network-skeleton' });
    else if (type === 'gateway') body = createEmpty({ icon: 'empty', title: 'Gateway', text: 'Ports und WAN des Gateways zeigt der Speed-Monitor. Hier stehen nur Switches und Access Points.', compact: true }).el;
    else body = emptyFor(portErr, {
      soonTitle: 'Port-Tachos kommen bald', soonText: 'Durchsatzdaten kommen, sobald der UniFi-Collector läuft.',
      failTitle: 'Keine Port-Raten', failText: 'Raten je Port liefert nur die klassische UniFi-API; die Integration-API kennt nur den Uplink.',
    });
    replace(D.main, h('h3', { class: 'pg-network-detail__head' }, 'Ports'), body);
    return;
  }
  const sig = JSON.stringify(ports.map(p => [p.port_idx, p.port_name]));
  if (!D.portRow || D.portSig !== sig) {
    for (const g of D.portGauges.values()) g.gauge.destroy();
    D.portGauges.clear();
    D.portRow = h('div', { class: 'pg-network-ports', role: 'group', 'aria-label': 'Ports' });
    for (const p of ports) {
      const gauge = createGauge({ size: 's', warnPct: WARN_PCT, critPct: CRIT_PCT });
      const peerEl = h('span', { class: 'pg-network-port__peer' });
      const linkEl = h('span', { class: 'pg-network-port__link' });
      const btn = h('button', { type: 'button', class: 'pg-network-gauge pg-network-gauge--port', onclick: () => { S.port = S.port === p.port_idx ? null : p.port_idx; renderDetail(); } }, gauge.el, h('span', { class: 'pg-network-port__caption' }, peerEl, linkEl));
      D.portGauges.set(p.port_idx, { gauge, btn, peerEl, linkEl });
      D.portRow.append(btn);
    }
    D.portSig = sig;
    const hint = h('p', { class: 'pg-network-detail__hint' }, 'Port anklicken: Verlauf darunter. Nochmals anklicken: zurück zum Uplink.');
    replace(D.main, h('h3', { class: 'pg-network-detail__head' }, `Ports (${ports.length} aktiv)`), D.portRow, hint);
  }
  for (const p of ports) {
    const g = D.portGauges.get(p.port_idx);
    const { label, peer } = portParts(p);
    g.gauge.configure({ label, sublabel: '' });
    g.peerEl.textContent = p.is_uplink ? `Uplink${peer ? ` · ${peer}` : ''}` : (peer || DASH);
    g.peerEl.title = g.peerEl.textContent;
    g.linkEl.textContent = fmtLink(p.link_mbps) || 'Link unbekannt';
    g.gauge.update(gaugeData(p));
    const isSel = S.port === p.port_idx;
    g.btn.classList.toggle('is-selected', isSel);
    g.btn.setAttribute('aria-pressed', String(isSel));
    g.btn.title = `${label}${peer ? ` · ${peer}` : ''}: Verlauf ${isSel ? 'ausblenden' : 'zeigen'}`;
  }
}

function renderApClients(D, node) {
  D.portGauges.clear(); D.portRow = null; D.portSig = null;
  const list = node ? nodes().filter(n => same(n.parent, node.id) && !isInfra(n)) : [];
  const table = createTable({
    columns: [
      { key: 'level', label: '', sortable: false, width: '18px', format: (v, r) => h('span', { class: `pg-network-dotx pg-network-dotx--${nodeLevel(r)}`, title: levelLabel(nodeLevel(r)) }) },
      { key: 'name', label: 'Client', format: (v, r) => h('span', null, v || r.id, r.type === 'agent' ? h('span', { class: 'pg-network-agent-tag', title: 'Agent' }, 'Agent') : null) },
      { key: 'band', label: 'Band', sortValue: r => (r.detail || {}).band, format: (v, r) => { const b = (r.detail || {}).band; return b ? `${String(b).replace('.', ',')} GHz` : DASH; } },
      { key: 'rssi', label: 'Signal', align: 'right', sortValue: r => (r.detail || {}).rssi, format: (v, r) => { const x = (r.detail || {}).rssi; return x == null ? DASH : `${fmtNumber(x)} dBm`; } },
      { key: 'ip', label: 'IP', sortValue: r => (r.detail || {}).ip, format: (v, r) => (r.detail || {}).ip || DASH },
    ],
    rows: list, rowKey: 'id', sort: { key: 'rssi', dir: 'asc' }, maxHeight: 260,
    onRowClick: (r) => S.ctx.navigate('devices', [r.id]),
    empty: 'Keine Clients verbunden', caption: 'Verbundene Clients',
  });
  replace(D.main, h('h3', { class: 'pg-network-detail__head' }, `Verbundene Clients (${list.length})`), table.el,
    h('p', { class: 'pg-network-detail__hint' }, 'Access Points haben keine Rate je Funkband: der Tacho zeigt den Uplink, daneben die Kanalauslastung.'));
}

// ---------- UniFi-Geräte ----------

function renderTable() {
  const err = errorOf(S.meta, 'unifi');
  const rows = unifiList();
  const sig = JSON.stringify([rows, S.sel, err && err.status]);
  if (sig === S.sigs.table) return;
  S.sigs.table = sig;
  const card = S.cards.unifi;
  const offline = rows.filter(r => r.state !== 1).length;
  card.update({
    subtitle: rows.length ? `${rows.length} Geräte` : '',
    status: rows.length ? (offline ? { level: 'error', label: `${offline} offline` } : { level: 'ok', label: 'Alle online' }) : null,
  });
  if (!rows.length) {
    S.tableMounted = false;
    card.setBody(emptyFor(err, {
      soonTitle: 'Geräteliste kommt bald', soonText: 'Die Liste erscheint, sobald der UniFi-Collector läuft.',
      failTitle: err ? 'Geräteliste nicht verfügbar' : 'Keine UniFi-Geräte', failText: err ? 'Der Server liefert gerade keine Geräteliste.' : 'UniFi hat noch keine Geräte gemeldet.',
    }));
    return;
  }
  const data = rows.map(r => ({ ...r, id: r.device_mac, _sel: same(r.device_mac, S.sel) }));
  const props = { rows: data };
  if (!S.table) {
    S.table = createTable({
      columns: [
        { key: 'device_name', label: 'Name', format: (v, r) => h('span', { class: r._sel ? 'pg-network-sel' : null }, v || r.device_mac) },
        { key: 'device_type', label: 'Typ', format: v => deviceTypeLabel(v) },
        { key: 'model', label: 'Modell' },
        { key: 'floor', label: 'Etage' },
        { key: 'ip', label: 'IP' },
        { key: 'num_sta', label: 'Clients', align: 'right', format: v => (v == null ? DASH : fmtNumber(v)) },
        { key: 'satisfaction', label: 'Zufriedenheit', align: 'right', format: v => (v == null ? DASH : fmtPercent(v)) },
        { key: 'uptime', label: 'Laufzeit', align: 'right', format: v => fmtDuration(v) },
        { key: 'state', label: 'Zustand', sortValue: r => (r.state === 1 ? 0 : 1), format: v => createChip({ level: v === 1 ? 'ok' : 'error', label: v === 1 ? 'online' : 'offline' }).el },
      ],
      rows: data, rowKey: 'device_mac', sort: { key: 'device_name', dir: 'asc' }, maxHeight: 420,
      onRowClick: r => select(r.device_mac), rowRole: 'button', caption: 'UniFi-Geräte',
    });
  } else S.table.update(props);
  if (!S.tableMounted) { card.setBody(S.table.el); S.tableMounted = true; }
}

// ---------------------------------------------------------------------------

function renderAll() {
  renderTopology();
  renderGauges();
  renderDetail();
  renderTable();
}

export default {
  title: 'Netz',
  ranges: true,
  fixtures: 'devices',

  sources(ctx) {
    const src = {
      topology: '/api/v2/topology',
      throughput: `/api/v2/lan/throughput?range=${encodeURIComponent(ctx.range)}&scope=uplinks`,
      unifi: '/api/v2/unifi/devices',
    };
    const mac = ctx.route.params[0];
    if (mac) src.port = `/api/v2/lan/throughput/${macPath(mac)}?range=${encodeURIComponent(ctx.range)}`;
    return src;
  },

  mount(el, ctx) {
    ensureCss();
    S = freshState(el, ctx);
    if (MOBILE) MOBILE.addEventListener('change', onMobileChange);
    S.toggle = h('button', {
      type: 'button', class: 'btn btn--flat pg-network-toggle', 'aria-pressed': 'true',
      onclick: () => { S.showClients = !S.showClients; renderTopology(); },
    }, h('span', { class: 'pg-network-toggle__box', 'aria-hidden': 'true' }), 'Clients zeigen');
    S.topo = createTopology({
      onSelect: n => select(n.id),
      onOpen: n => ctx.navigate('devices', [n.id]),
    });
    S.topoScroll = h('div', { class: 'pg-network-topo-scroll', tabindex: -1 }, S.topo.el);
    S.cards.topo = createCard({ title: 'Netzplan', actions: [S.toggle], body: h('div', { class: 'skeleton pg-network-skeleton' }), footer: legend() });
    S.gaugeRow = h('div', { class: 'gauges pg-network-gauges' });
    S.cards.gauges = createCard({ title: 'Interner Verkehr', body: h('div', { class: 'skeleton pg-network-skeleton' }) });
    S.cards.unifi = createCard({ title: 'UniFi-Geräte', body: h('div', { class: 'skeleton pg-network-skeleton' }) });
    S.detailSlot = h('div', { class: 'span-12 pg-network-detail-slot', hidden: true });

    el.append(
      pageHeader('Netz', 'Gateway, Switches, Access Points und Clients · interner Verkehr'),
      h('div', { class: 'grid pg-network' },
        h('div', { class: 'span-12' }, S.cards.topo.el),
        h('div', { class: 'span-12' }, S.cards.gauges.el),
        S.detailSlot,
        h('div', { class: 'span-12' }, S.cards.unifi.el)),
    );
  },

  update(data, meta, ctx) {
    if (!S) return;
    S.ctx = ctx;
    S.data = data || {};
    S.meta = meta || { errors: {} };
    renderAll();
  },

  route(ctx) {
    if (!S) return;
    const prev = S.sel;
    S.ctx = ctx;
    S.sel = ctx.route.params[0] || null;
    if (!same(prev, S.sel)) {
      S.port = null;
      // Port-Daten des alten Geräts nicht mehr zeigen, bis der Poller neue liefert
      S.data = { ...S.data }; delete S.data.port;
      if (S.meta && S.meta.errors) { S.meta = { ...S.meta, errors: { ...S.meta.errors } }; delete S.meta.errors.port; }
      renderAll();
      if (S.sel && S.detail) requestAnimationFrame(() => S.detail && S.detail.card.el.scrollIntoView({ behavior: 'smooth', block: 'nearest' }));
    }
  },

  unmount() {
    if (MOBILE) MOBILE.removeEventListener('change', onMobileChange);
    if (!S) return;
    destroyDetail();
    for (const g of S.gauges.values()) g.gauge.destroy();
    S.gauges.clear();
    if (S.topo) S.topo.destroy();
    S = null;
  },
};
