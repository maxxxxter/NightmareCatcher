// Seite „Muster“ (P7): Heatmap Wochentag × Stunde und wiederkehrende Muster.
// Quelle: GET /api/v2/patterns?range= → PatternsOut { range, heatmap: { days, cells[7][24], total, max }, patterns: [...] }
import { h, replace } from '../../core/dom.js';
import { pageHeader } from '../../core/page.js';
import { categoryLabel, fmtNumber, RANGE_LABELS } from '../../core/format.js';
import { createCard, createChip, createMetric, createHeatmap, createEmpty } from '../../components/index.js';

const DAYS = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
const DAY_NAMES = ['Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag'];
const HOURS = Array.from({ length: 24 }, (_, i) => String(i));
const SHORT_RANGES = ['5m', '1h'];
const CSS_ID = 'pg-patterns-css';
const NOT_READY = 'Muster erkennt der Server, sobald die Diagnose läuft.';

// ---------- Hilfen (rein) ----------

/** [0..6] → „täglich“, „Mo–Fr“, „Sa, So“, „Mo–Mi, Fr“. */
export function fmtWeekdays(days) {
  const d = [...new Set((days || []).filter(x => x >= 0 && x <= 6))].sort((a, b) => a - b);
  if (!d.length) return null;
  if (d.length === 7) return 'täglich';
  const runs = [];
  for (const x of d) {
    const last = runs[runs.length - 1];
    if (last && x === last[1] + 1) last[1] = x; else runs.push([x, x]);
  }
  return runs.flatMap(([a, b]) => {
    if (a === b) return [DAYS[a]];
    if (b - a === 1) return [DAYS[a], DAYS[b]];
    return [`${DAYS[a]}–${DAYS[b]}`];
  }).join(', ');
}

/** 19, 22 → „19–22 Uhr“. */
export function fmtHours(from, to) {
  if (from == null && to == null) return null;
  if (to == null || from === to) return `${from ?? to} Uhr`;
  if (from == null) return `bis ${to} Uhr`;
  return `${from}–${to} Uhr`;
}

/** '2.4' → „2,4 GHz“. */
export function fmtBand(band) {
  if (band == null || band === '') return null;
  const s = String(band).replace(/\s*ghz$/i, '').replace('.', ',');
  return `${s} GHz`;
}

/** Stunden eines Musters (hour_to eingeschlossen, über Mitternacht möglich). */
function patternHours(p) {
  const from = p.hour_from; const to = p.hour_to ?? p.hour_from;
  if (from == null) return new Set(HOURS.map(Number));
  const out = new Set();
  for (let i = 0, hr = from; i < 24; i += 1, hr = (hr + 1) % 24) { out.add(hr); if (hr === to) break; }
  return out;
}

function patternDays(p) {
  const d = (p.weekdays || []).filter(x => x >= 0 && x <= 6);
  return new Set(d.length ? d : [0, 1, 2, 3, 4, 5, 6]);
}

function normCells(cells) {
  return DAYS.map((_, d) => HOURS.map((_, hr) => {
    const v = cells && cells[d] ? cells[d][hr] : null;
    return v == null || !isFinite(v) ? null : Number(v);
  }));
}

function sums(cells) {
  const day = cells.map(r => r.reduce((a, v) => a + (v || 0), 0));
  const hour = HOURS.map((_, hr) => cells.reduce((a, r) => a + (r[hr] || 0), 0));
  const argmax = arr => arr.reduce((best, v, i) => (v > arr[best] ? i : best), 0);
  return { day, hour, topDay: argmax(day), topHour: argmax(hour) };
}

/** „1 Meldung“, „2 Meldungen“ (Ein-/Mehrzahl). */
function meldungen(n) { return `${fmtNumber(n)} ${n === 1 ? 'Meldung' : 'Meldungen'}`; }

function periodLabel(data, ctx) {
  const days = data && data.heatmap && data.heatmap.days;
  if (days === 1) return 'letzte 24 Stunden';
  if (days > 1) return `letzte ${fmtNumber(days)} Tage`;
  const r = (data && data.range) || ctx.range;
  return RANGE_LABELS[r] ? `letzte ${RANGE_LABELS[r]}` : '';
}

// ---------- Seitenmodul ----------

let st = null;

function ensureCss() {
  if (document.getElementById(CSS_ID)) return;
  document.head.append(h('link', { id: CSS_ID, rel: 'stylesheet', href: new URL('./patterns.css', import.meta.url).href }));
}

function buildHint(ctx) {
  return h('div', { class: 'pg-patterns-hint', role: 'note' },
    h('span', { class: 'pg-patterns-hint__text' },
      h('strong', null, 'Für Muster eignen sich 7 oder 30 Tage. '),
      `Im Zeitraum ${RANGE_LABELS[ctx.range] || ctx.range} sind wiederkehrende Zeiten kaum zu erkennen.`),
    h('button', { type: 'button', class: 'btn', onclick: () => ctx.setQuery({ range: '30d' }) }, '30 Tage zeigen'));
}

function renderHint(ctx) {
  const show = SHORT_RANGES.includes(ctx.range);
  if (show) replace(st.hintSlot, buildHint(ctx)); else st.hintSlot.replaceChildren();
}

function emptyBoth(icon, title, text) {
  st.heatCard.update({ status: icon === 'error' ? { level: 'error', label: 'Fehler' } : { level: 'unknown', label: 'Keine Daten' }, subtitle: '' });
  st.heatCard.setBody(createEmpty({ icon, title, text }).el);
  st.listCard.update({ status: null });
  st.listCard.setBody(createEmpty({ icon, title: icon === 'soon' ? 'Noch keine Muster' : title, text, compact: true }).el);
  st.heatmap = null; st.lastKey = null; st.entries = []; st.patterns = [];
}

// Heatmap-Karte
function renderHeat(data, ctx) {
  const hm = data.heatmap || {};
  const cells = normCells(hm.cells);
  const s = sums(cells);
  const total = hm.total ?? s.day.reduce((a, v) => a + v, 0);
  const period = periodLabel(data, ctx);
  st.cells = cells;
  st.sums = s;

  st.heatCard.update({
    subtitle: period,
    status: total > 0 ? { level: 'warning', label: meldungen(total) } : { level: 'ok', label: 'Ruhig' },
  });

  if (!total) {
    st.heatmap = null;
    st.heatCard.setBody(createEmpty({ icon: 'ok', title: 'Keine Warnungen oder Störungen', text: `Im Zeitraum (${period}) gab es nichts, was sich häufen könnte.` }).el);
    return;
  }

  st.heatmap = createHeatmap({
    rows: DAYS, cols: HOURS, values: cells, max: hm.max || undefined,
    color: 'warning', unit: 'Meldungen', colLabelEvery: 3,
    format: v => meldungen(v),
    ariaLabel: `Warnungen und Störungen nach Wochentag und Stunde, ${period}`,
  });
  st.heatWrap = h('div', { class: 'pg-patterns-heatwrap', tabindex: '0', 'aria-label': 'Heatmap, waagerecht scrollbar' }, st.heatmap.el);
  st.focusSlot = h('div', { 'aria-live': 'polite' });

  const days = hm.days >= 1 ? hm.days : null;
  const pct = v => (total ? Math.round((v / total) * 100) : 0);
  const metrics = h('div', { class: 'pg-patterns-metrics' },
    createMetric({ label: 'Meldungen', value: total, hint: days ? `Ø ${fmtNumber(total / days, total / days < 10 ? 1 : 0)} pro Tag` : period }).el,
    createMetric({ label: 'Schlimmste Stunde', value: `${s.topHour}–${(s.topHour + 1) % 24}`, unit: 'Uhr', level: 'warning', colorValue: true,
      hint: `${meldungen(s.hour[s.topHour])} · ${pct(s.hour[s.topHour])} %` }).el,
    createMetric({ label: 'Schlimmster Tag', value: DAY_NAMES[s.topDay], level: 'warning',
      hint: `${meldungen(s.day[s.topDay])} · ${pct(s.day[s.topDay])} %` }).el,
    createMetric({ label: 'Spitze je Feld', value: hm.max ?? Math.max(...cells.flat().map(v => v || 0)),
      hint: 'Meldungen in einer Stunde eines Wochentags' }).el,
  );

  const dayMax = Math.max(1, ...s.day);
  const dayBars = h('div', { class: 'pg-patterns-days', role: 'list', 'aria-label': 'Meldungen je Wochentag' },
    ...s.day.flatMap((v, d) => [
      h('span', { class: 'pg-patterns-days__label', 'aria-hidden': 'true' }, DAYS[d]),
      h('span', { class: 'pg-patterns-track', role: 'listitem', 'aria-label': `${DAY_NAMES[d]}: ${meldungen(v)}` },
        h('span', { class: `pg-patterns-fill${d === s.topDay ? ' pg-patterns-fill--top' : ''}`, style: { width: `${(v / dayMax) * 100}%`, display: 'block' } })),
      h('span', { class: 'pg-patterns-days__val', 'aria-hidden': 'true' }, fmtNumber(v)),
    ]));

  const hourMax = Math.max(1, ...s.hour);
  st.hourBars = s.hour.map((v, hr) => h('span', {
    class: `pg-patterns-hours__bar${hr === s.topHour ? ' pg-patterns-hours__bar--top' : ''}`,
    style: { height: `${(v / hourMax) * 100}%` },
  }));
  const hourChart = h('div', null,
    h('div', { class: 'pg-patterns-hours', role: 'list', 'aria-label': 'Meldungen je Stunde' },
      ...st.hourBars.map((bar, hr) => h('span', {
        class: 'pg-patterns-hours__col', role: 'listitem',
        title: `${hr}–${(hr + 1) % 24} Uhr: ${meldungen(s.hour[hr])}`,
        'aria-label': `${hr} bis ${(hr + 1) % 24} Uhr: ${meldungen(s.hour[hr])}`,
      }, bar))),
    h('div', { class: 'pg-patterns-hours__labels', 'aria-hidden': 'true' }, ...HOURS.map(x => h('span', null, Number(x) % 3 === 0 ? x : ''))));

  st.heatCard.setBody(
    st.focusSlot,
    st.heatWrap,
    h('div', { class: 'pg-patterns-summary' },
      metrics,
      h('div', { class: 'pg-patterns-dist' },
        h('div', null, h('div', { class: 'pg-patterns-dist__title' }, 'Je Wochentag'), dayBars),
        h('div', null, h('div', { class: 'pg-patterns-dist__title' }, 'Je Stunde'), hourChart))),
  );
}

// Musterliste
function patternEntry(p, idx) {
  const conf = p.confidence != null && isFinite(p.confidence) ? Math.round(Math.max(0, Math.min(1, p.confidence)) * 100) : null;
  const wd = fmtWeekdays(p.weekdays);
  const hrs = fmtHours(p.hour_from, p.hour_to);
  const band = fmtBand(p.band);
  const chip = (label, level = 'unknown', plain = true, title) => createChip({ level, label, plain, title }).el;
  const chips = [
    wd && chip(wd, 'info', true, 'Wochentage'),
    hrs && chip(hrs, 'info', true, 'Uhrzeit'),
    p.floor && chip(p.floor, 'unknown', true, 'Etage'),
    band && chip(band, 'unknown', true, 'WLAN-Band'),
    p.category && chip(categoryLabel(p.category), 'warning', false, 'Kategorie'),
  ].filter(Boolean);

  const confLevelText = conf == null ? '' : conf >= 75 ? 'hoch' : conf >= 50 ? 'mittel' : 'gering';
  const btn = h('button', {
    type: 'button', class: 'pg-patterns-item', 'aria-pressed': 'false',
    'aria-label': `${p.text || 'Muster'}. ${[wd, hrs, p.floor, band, p.category && categoryLabel(p.category)].filter(Boolean).join(', ')}. ${p.occurrences ?? 0} Mal. Sicherheit ${conf ?? '–'} Prozent. In der Heatmap hervorheben`,
    onclick: () => select(idx),
  },
  h('span', { class: 'pg-patterns-item__text' }, p.text || 'Muster ohne Beschreibung'),
  h('span', { class: 'pg-patterns-item__chips' }, chips),
  h('span', { class: 'pg-patterns-item__foot' },
    createMetric({ label: 'Sicherheit', value: conf, unit: '%', percent: conf, level: 'info', size: 'sm', hint: confLevelText ? `Erkennung ${confLevelText}` : null }).el,
    h('span', { class: 'pg-patterns-item__occ' },
      h('span', { class: 'pg-patterns-item__occ-num' }, `${fmtNumber(p.occurrences ?? 0)}×`),
      h('span', { class: 'pg-patterns-item__occ-label' }, 'aufgetreten'))));

  const li = h('li', { class: 'pg-patterns-entry' }, btn,
    h('div', { class: 'pg-patterns-links' }, h('a', { href: '#/devices' }, 'Betroffene Geräte →')));
  return { li, btn, p };
}

function renderList(data) {
  const list = [...(data.patterns || [])].sort((a, b) => (b.confidence ?? 0) - (a.confidence ?? 0));
  st.patterns = list;
  st.listCard.update({ status: list.length ? { level: 'info', label: `${list.length} erkannt` } : { level: 'ok', label: 'Keine' } });
  if (!list.length) {
    st.entries = [];
    st.listCard.setBody(createEmpty({ icon: 'ok', title: 'Keine wiederkehrenden Muster', text: 'Im Zeitraum wiederholt sich keine Störung zu festen Zeiten.', compact: true }).el);
    return;
  }
  st.entries = list.map(patternEntry);
  st.listCard.setBody(
    h('ul', { class: 'pg-patterns-list', 'aria-label': 'Erkannte Muster, nach Sicherheit sortiert' }, st.entries.map(e => e.li)),
    h('p', { class: 'pg-patterns-note', style: { margin: '8px 0 0' } }, 'Muster antippen, um die Zeiten in der Heatmap hervorzuheben.'),
  );
}

// Auswahl → Hervorhebung
function select(idx) {
  st.selected = st.selected === idx ? null : idx;
  applySelection();
}

function applySelection() {
  if (!st) return;
  const sel = st.selected != null ? st.patterns[st.selected] : null;
  if (st.selected != null && !sel) st.selected = null;
  for (const [i, e] of (st.entries || []).entries()) {
    const on = i === st.selected;
    e.btn.setAttribute('aria-pressed', String(on));
    e.li.classList.toggle('is-active', on);
  }
  if (!st.heatmap) return;
  const cellsEls = st.heatmap.el.querySelectorAll('.heatmap__cell');
  const grid = st.heatmap.el.querySelector('.heatmap');
  grid.classList.toggle('pg-patterns-heat--focus', !!sel);
  const days = sel ? patternDays(sel) : null;
  const hrs = sel ? patternHours(sel) : null;
  let hits = 0;
  cellsEls.forEach((c, i) => {
    const on = !!sel && days.has(Math.floor(i / 24)) && hrs.has(i % 24);
    c.classList.toggle('pg-patterns-hl', on);
    if (on) hits += st.cells[Math.floor(i / 24)][i % 24] || 0;
  });
  (st.hourBars || []).forEach((b, hr) => b.classList.toggle('pg-patterns-hl-bar', !!sel && hrs.has(hr)));
  if (sel) {
    const total = st.sums.day.reduce((a, v) => a + v, 0);
    replace(st.focusSlot, h('div', { class: 'pg-patterns-focusbar' },
      h('span', { class: 'pg-patterns-focusbar__text' },
        h('strong', null, `${[fmtWeekdays(sel.weekdays), fmtHours(sel.hour_from, sel.hour_to)].filter(Boolean).join(', ')}: `),
        `${fmtNumber(hits)} von ${meldungen(total)} ${hits === 1 ? 'fällt' : 'fallen'} in dieses Fenster`),
      h('button', { type: 'button', class: 'btn', onclick: () => { st.selected = null; applySelection(); } }, 'Hervorhebung aufheben')));
  } else st.focusSlot.replaceChildren();
}

export default {
  title: 'Muster',
  ranges: true,
  fixtures: 'devices',
  sources(ctx) { return { patterns: `/api/v2/patterns?range=${encodeURIComponent(ctx.range)}` }; },

  mount(el, ctx) {
    ensureCss();
    st = { selected: null, lastKey: null, patterns: [], entries: [] };
    st.hintSlot = h('div');
    st.heatCard = createCard({ title: 'Wann es ruckelt', subtitle: '', status: { level: 'unknown', label: 'Lade …' },
      body: createEmpty({ icon: 'soon', title: 'Lade Daten …', compact: true }).el });
    st.listCard = createCard({ title: 'Wiederkehrende Muster', status: null,
      body: createEmpty({ icon: 'soon', title: 'Lade Muster …', compact: true }).el });
    st.onKey = (e) => { if (e.key === 'Escape' && st && st.selected != null) { st.selected = null; applySelection(); } };
    document.addEventListener('keydown', st.onKey);
    renderHint(ctx);
    el.append(
      pageHeader('Muster', 'Wann es wiederkehrend ruckelt'),
      st.hintSlot,
      h('div', { class: 'grid' },
        h('div', { class: 'span-8' }, st.heatCard.el),
        h('div', { class: 'span-4' }, st.listCard.el)),
    );
  },

  update(data, meta, ctx) {
    if (!st) return;
    renderHint(ctx);
    const err = meta && meta.errors && meta.errors.patterns;
    const d = data && data.patterns;
    if (err) {
      if (err.notImplemented) emptyBoth('soon', 'Muster noch nicht verfügbar', NOT_READY);
      else if (err.status === 404) emptyBoth('soon', 'Muster noch nicht verfügbar', NOT_READY);
      else if (err.status === 0) emptyBoth('offline', 'Keine Verbindung', 'Der Server ist gerade nicht erreichbar.');
      else emptyBoth('error', 'Muster konnten nicht geladen werden', 'Der Server meldet einen Fehler. Die Anzeige versucht es weiter.');
      return;
    }
    if (!d) { emptyBoth('empty', 'Noch keine Daten', NOT_READY); return; }
    const key = JSON.stringify([d, ctx.range]);
    if (key === st.lastKey) return;
    st.lastKey = key;
    renderHeat(d, ctx);
    renderList(d);
    applySelection();
  },

  unmount() {
    if (st && st.onKey) document.removeEventListener('keydown', st.onKey);
    st = null;
    const link = document.getElementById(CSS_ID);
    if (link) link.remove();
  },
};
