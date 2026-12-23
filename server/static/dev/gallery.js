// Galerie aller B2-Komponenten. ?theme=unifi|hell|radler|all (Standard: all = alle Themes untereinander).
import { h } from '../js/core/dom.js';
import {
  createCard, createChip, createMetric, createChart, createSparkline, createHeatmap,
  createTable, createEventList, createEmpty, createLights, createRangeSelect, createGauge,
} from '../js/components/index.js';
import { fmtMs, fmtDbm, fmtPercent, fmtRelative } from '../js/core/format.js';

const params = new URLSearchParams(location.search);
const mode = params.get('theme') || 'all';
const THEMES = [['unifi', 'UniFi'], ['hell', 'Hell'], ['radler', 'Radler Labs']];

// Theme-Umschalter
const sw = document.getElementById('theme-switch');
for (const [id, label] of [...THEMES, ['all', 'Alle']]) {
  sw.append(h('a', { class: 'range__btn', href: `?theme=${id}`, 'aria-pressed': String(mode === id), style: { textDecoration: 'none' } }, label));
}

// ---------- Beispieldaten (deterministisch) ----------
let seed = 7;
const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
const now = Math.floor(Date.now() / 1000);
function series(n, step, base, noise, spikes = []) {
  return Array.from({ length: n }, (_, i) => {
    const t = now - (n - 1 - i) * step;
    let v = base + (rnd() - 0.5) * noise + Math.sin(i / 9) * noise * 0.4;
    for (const [at, height] of spikes) if (Math.abs(i - at) < 3) v += height * (1 - Math.abs(i - at) / 3);
    if (i === Math.floor(n * 0.42)) return [t, null]; // Lücke
    return [t, Math.max(0, +v.toFixed(1))];
  });
}
const lat = series(144, 600, 18, 8, [[100, 90]]);
const latGw = series(144, 600, 4, 2, [[100, 10]]);
const latNet = series(144, 600, 24, 10, [[60, 40]]);
const thrDown = series(144, 600, 420, 160).map(([t, v]) => [t, v == null ? null : v * 1e6]);
const thrUp = series(144, 600, 40, 20).map(([t, v]) => [t, v == null ? null : v * 1e6]);

const EVENTS = [
  { id: 1, ts: now - 240, severity: 'critical', category: 'wifi_congestion', device_name: 'AP 1.OG', floor: 'OG', source: 'unifi', message: 'Kanal 6 zu 78 % ausgelastet' },
  { id: 2, ts: now - 1300, severity: 'warning', category: 'ping_latency', device_name: 'Notebook-Marc', floor: 'OG', source: 'agent', message: 'Gateway-Ping 92 ms (sonst 4 ms)' },
  { id: 3, ts: now - 5400, severity: 'warning', category: 'wifi_roaming', device_name: 'TV-Box', floor: 'EG', source: 'unifi', message: '6 AP-Wechsel in 10 Minuten' },
  { id: 4, ts: now - 90000, severity: 'info', category: 'user_marker', device_name: 'Notebook-Marc', source: 'user', message: 'Marker gesetzt: „Videocall ruckelt“' },
  { id: 5, ts: now - 200000, severity: 'critical', category: 'device_offline', device_name: 'Switch Keller <script>', floor: 'KG', source: 'unifi', message: 'Name mit Sonderzeichen wird als Text angezeigt' },
];
const DEVICES = [
  { id: 'a', name: 'Notebook-Marc', floor: 'OG', ap: 'AP 1.OG', rssi: -67, p95: 41.2, loss: 0.4, seen: now - 30 },
  { id: 'b', name: 'TV-Box', floor: 'EG', ap: 'AP EG', rssi: -71, p95: 88.0, loss: 2.1, seen: now - 12 },
  { id: 'c', name: 'NAS', floor: 'KG', ap: null, rssi: null, p95: 1.2, loss: 0, seen: now - 4 },
  { id: 'd', name: 'Handy-Lena', floor: 'OG', ap: 'AP 1.OG', rssi: -58, p95: 22.5, loss: 0, seen: now - 600 },
];
const DAYS = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
const HOURS = Array.from({ length: 24 }, (_, i) => String(i));
const HEAT = DAYS.map((_, d) => HOURS.map((_, hr) => {
  if (d === 2 && hr === 3) return null;
  const evening = hr >= 19 && hr <= 22 ? 6 + (d < 5 ? 4 : 1) : 0;
  return Math.round(rnd() * 2 + evening * rnd());
}));

// ---------- Aufbau je Theme ----------
function section(title, code, ...cards) {
  return [h('div', { class: 'gal-section' }, h('h2', null, title), code ? h('code', null, code) : null), h('div', { class: 'grid' }, ...cards)];
}
function span(n, node) { const wrap = h('div', { class: `span-${n}` }, node); return wrap; }

function buildTheme(themeId, label) {
  const root = h('div', { class: 'gal-theme', 'data-theme': themeId });
  root.append(h('h1', { style: { margin: '4px' } }, `Theme „${label}“`));

  // Navigationsleiste (Muster)
  const navRange = createRangeSelect({ value: '24h' });
  root.append(h('div', { class: 'nav', style: { position: 'static', borderRadius: 'var(--radius-card)', marginTop: '8px' } },
    h('button', { class: 'flat-btn nav__menu-btn', type: 'button', 'aria-label': 'Menü' }, '☰'),
    h('span', { class: 'nav__brand' }, h('img', { class: 'nav__logo', src: '/static/design/logo.svg', alt: '' }), 'NightmareCatcher'),
    h('nav', { class: 'nav__pages', 'aria-label': 'Seiten (Beispiel)' },
      ...['Übersicht', 'Störungen', 'Geräte', 'Netz', 'Muster', 'Einstellungen'].map((t, i) => h('a', { class: 'nav__link', href: '#', 'aria-current': i === 0 ? 'page' : null }, t))),
    h('div', { class: 'nav__right' }, navRange.el)));

  // Farben
  const tokens = ['background', 'title-bar', 'card', 'graph-bg', 'grid', 'border', 'text', 'muted', 'down', 'up', 'ping', 'plan', 'ok', 'warning', 'error', 'accent'];
  root.append(...section('Farben', 'css/tokens.css', span(12, h('div', { class: 'swatches' }, ...tokens.map(t => h('div', { class: 'swatch' },
    h('div', { class: 'swatch__color', style: { background: `var(--c-${t})` } }), h('div', { class: 'swatch__label' }, `--c-${t}`)))))));

  // Karten, Chips, Kennzahlen
  const chips = h('div', { class: 'row' }, ...['ok', 'warning', 'error', 'info', 'unknown'].map(l => createChip({ level: l }).el), createChip({ level: 'info', label: 'ohne Punkt', plain: true }).el);
  const m1 = createMetric({ label: 'Gateway-Ping', value: 4.2, digits: 1, unit: 'ms', hint: 'Mittel 24 h: 3,9 ms' });
  const m2 = createMetric({ label: 'Kanalauslastung 2,4 GHz', value: 78, unit: '%', percent: 78, hint: 'AP 1.OG, Kanal 6' });
  const m3 = createMetric({ label: 'Gateway-CPU', value: 93, unit: '%', percent: 93 });
  const m4 = createMetric({ label: 'Paketverlust', value: null, unit: '%', hint: 'keine Messung' });
  const spark = createSparkline({ data: lat.slice(-60), color: 'ping', ariaLabel: 'Ping-Verlauf der letzten 10 Stunden' });
  const card1 = createCard({
    title: 'Notebook-Marc', subtitle: 'OG · WLAN 5 GHz · Agent 2.0', status: { level: 'warning', label: 'Auffällig' },
    body: [h('div', { class: 'metrics' }, m1.el, m2.el, m3.el, m4.el), h('div', { style: { marginTop: '10px' } }, h('div', { class: 'metric__label' }, 'Ping-Verlauf'), spark.el)],
    footer: `Letzte Meldung ${fmtRelative(now - 30)}`,
  });
  const card2 = createCard({ title: 'Status-Chips', subtitle: 'createChip', body: chips });
  const card3 = createCard({ title: 'Klickbare Karte', subtitle: 'onClick, Enter/Leertaste', status: { level: 'ok' }, onClick: () => {}, body: h('p', { class: 'muted' }, 'Ganze Karte ist ein Link, Knöpfe darin bleiben eigenständig.') });
  root.append(...section('Karte, Chip, Kennzahl', 'createCard · createChip · createMetric · createSparkline', span(8, card1.el), span(4, h('div', { class: 'stack' }, card2.el, card3.el))));

  // Diagramme
  const chartLat = createChart({
    series: [
      { id: 'inet', label: 'Internet', color: 'ping', data: latNet, fill: 0 },
      { id: 'dev', label: 'Gerät', color: 'down', data: lat, fill: 0.28 },
      { id: 'gw', label: 'Gateway', color: 'up', data: latGw, fill: 0.18 },
    ],
    unit: 'ms', limit: { value: 80, label: 'Schwelle 80 ms' }, range: '24h', ranges: true, height: 200,
  });
  const chartThr = createChart({
    series: [
      { id: 'down', label: 'Download', color: 'down', data: thrDown, fill: 0.28 },
      { id: 'up', label: 'Upload', color: 'up', data: thrUp, fill: 0.18 },
    ],
    format: v => `${Math.round(v / 1e6)} M`, range: '24h', height: 200, title: 'Durchsatz (Beispiel, vom Speed-Monitor)',
  });
  const chartEmpty = createChart({ series: [{ id: 'x', label: 'Gerät', color: 'down', data: [] }], range: '1h', height: 120 });
  root.append(...section('Diagramme', 'createChart · createRangeSelect',
    span(6, createCard({ title: 'Latenz', subtitle: 'Fläche + Linie, Grenzlinie, Zeitraumknöpfe, Lücke', body: chartLat.el }).el),
    span(6, createCard({ title: 'Durchsatz', subtitle: 'Download 28 %, Upload 18 % Deckkraft', body: chartThr.el }).el),
    span(12, createCard({ title: 'Leeres Diagramm', subtitle: 'empty-Text', body: chartEmpty.el }).el)));

  // Tachos (interner Verkehr)
  const gaugeRow = (size) => h('div', { class: 'gauges' },
    ...[
      { o: { label: 'Uplink Switch OG', sublabel: '1 Gbit/s' }, d: { utilizationPct: 34, rxBps: 340e6, txBps: 88e6, linkMbps: 1000 } },
      { o: { label: 'AP 1.OG', sublabel: 'Uplink · Kanal 78 %' }, d: { utilizationPct: 76, rxBps: 61e6, txBps: 760e6, linkMbps: 1000 } },
      { o: { label: 'Port 7 · NAS', sublabel: '1 Gbit/s' }, d: { utilizationPct: 94, rxBps: 940e6, txBps: 12e6, linkMbps: 1000 } },
      { o: { label: 'Port 3 · TV', sublabel: 'Link unbekannt' }, d: { utilizationPct: null, rxBps: 18.4e6, txBps: 0.9e6, linkMbps: null } },
      { o: { label: 'Uplink AP Keller', sublabel: 'keine Daten' }, d: { utilizationPct: null, rxBps: null, txBps: null, linkMbps: null } },
    ].map(({ o, d }) => { const g = createGauge({ ...o, size }); g.update(d); return g.el; }));
  root.append(...section('Tachos (interner Verkehr)', 'createGauge · mount(el, opts)',
    span(12, createCard({ title: 'Größe l', subtitle: 'ok · warning ab 70 % · error ab 90 % · ohne Link · ohne Daten', body: gaugeRow('l') }).el),
    span(6, createCard({ title: 'Größe m', body: gaugeRow('m') }).el),
    span(6, createCard({ title: 'Größe s', body: gaugeRow('s') }).el)));

  // Ampeln + Heatmap
  const lights = createLights({ items: [
    { id: 'agents', label: 'Agenten', level: 'ok', detail: '4 von 4 aktiv' },
    { id: 'lan', label: 'LAN', level: 'ok', detail: 'keine Port-Fehler' },
    { id: 'wlan', label: 'WLAN', level: 'warning', detail: 'AP 1.OG ausgelastet' },
    { id: 'gw', label: 'Gateway', level: 'error', detail: 'CPU 93 %' },
    { id: 'inet', label: 'Internet', level: 'unknown', detail: 'Speed-Monitor fehlt' },
  ] });
  const heat = createHeatmap({ rows: DAYS, cols: HOURS, values: HEAT, color: 'error', unit: 'Ereignisse', ariaLabel: 'Ereignisse nach Wochentag und Stunde' });
  root.append(...section('Ampel und Heatmap', 'createLights · createHeatmap',
    span(12, createCard({ title: 'Gesundheit je Bereich', status: { level: 'warning', label: 'Auffällig' }, body: lights.el }).el),
    span(12, createCard({ title: 'Wann es ruckelt', subtitle: 'Wochentag × Stunde, 30 Tage', body: heat.el }).el)));

  // Tabelle + Ereignisliste
  const table = createTable({
    caption: 'Geräte',
    columns: [
      { key: 'name', label: 'Gerät' },
      { key: 'floor', label: 'Etage' },
      { key: 'ap', label: 'Access Point', format: v => v || 'LAN' },
      { key: 'rssi', label: 'Signal', align: 'right', format: v => fmtDbm(v) },
      { key: 'p95', label: 'Latenz p95', align: 'right', format: v => fmtMs(v) },
      { key: 'loss', label: 'Verlust', align: 'right', format: v => createChip({ level: v >= 2 ? 'error' : v > 0 ? 'warning' : 'ok', label: fmtPercent(v, 1) }).el },
      { key: 'seen', label: 'Zuletzt', align: 'right', format: v => fmtRelative(v) },
    ],
    rows: DEVICES, sort: { key: 'p95', dir: 'desc' }, onRowClick: () => {}, maxHeight: 260,
  });
  const events = createEventList({ events: EVENTS, maxHeight: 300, onClick: () => {} });
  root.append(...section('Tabelle und Ereignisliste', 'createTable · createEventList',
    span(6, createCard({ title: 'Geräte', subtitle: 'sortierbar, Zeilen klickbar', body: table.el }).el),
    span(6, createCard({ title: 'Ereignisse', subtitle: 'neueste zuerst', body: events.el }).el)));

  // Leerzustände + Knöpfe
  root.append(...section('Leerzustände, Knöpfe', 'createEmpty · .btn',
    span(4, createCard({ title: 'Alles ruhig', body: createEmpty({ icon: 'ok', title: 'Gerade alles in Ordnung', text: 'Keine offenen Störungen.' }).el }).el),
    span(4, createCard({ title: 'Keine Daten', body: createEmpty({ icon: 'offline', title: 'Noch keine Agenten', text: 'Starte den Agenten auf einem PC.', action: { label: 'Anleitung', onClick: () => {} } }).el }).el),
    span(4, createCard({ title: 'Knöpfe', body: h('div', { class: 'row' },
      h('button', { class: 'btn btn--primary', type: 'button' }, 'Marker setzen'),
      h('button', { class: 'btn', type: 'button' }, 'Testen'),
      h('button', { class: 'btn btn--flat', type: 'button' }, 'Abbrechen'),
      h('button', { class: 'btn', type: 'button', disabled: true }, 'Gesperrt')) }).el)));

  // Schrift
  root.append(...section('Schrift', '--fs-*', span(12, createCard({ title: 'Kartentitel 11 pt fett', subtitle: 'Nebeninfo in muted', body: [
    h('div', { class: 'metric__value' }, '26 pt ', h('span', { class: 'metric__unit' }, 'große Zahl')),
    h('p', null, 'Grundschrift 10 pt: NightmareCatcher findet heraus, warum es im Heimnetz ruckelt.'),
    h('p', { class: 'muted', style: { fontSize: 'var(--fs-range)' } }, 'Zeitraum-Knöpfe und Fußzeilen 9 pt'),
    h('p', { class: 'muted', style: { fontSize: 'var(--fs-axis)' } }, 'Achsen 8 pt'),
  ] }).el)));
  return root;
}

const target = document.getElementById('gallery');
if (mode === 'all') {
  document.documentElement.removeAttribute('data-theme');
  for (const [id, label] of THEMES) target.append(buildTheme(id, label));
} else {
  const t = THEMES.find(x => x[0] === mode) || THEMES[0];
  document.documentElement.setAttribute('data-theme', t[0]);
  target.append(buildTheme(t[0], t[1]));
}
