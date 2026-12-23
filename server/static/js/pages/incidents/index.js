// Seite „Störungen“ (P6, F13): Störungsfälle (gruppierte Ereignisse) mit Ursache, Belegen,
// Zeitachse und Traceroutes; darunter die Ereignisliste mit Filtern.
// Adressen: #/incidents[?status=open|closed&tab=events&sev=&cat=&dev=&floor=]  ·  #/incidents/<id>
// Daten: GET /api/v2/incidents, /api/v2/incidents/{id} (P3), /api/v2/events (B1).
import { h, replace } from '../../core/dom.js';
import { pageHeader } from '../../core/page.js';
import {
  fmtDate, fmtDateTime, fmtTime, fmtDuration, fmtMs, fmtNumber, categoryLabel, severityLevel, severityLabel, RANGE_LABELS, DASH,
} from '../../core/format.js';
import { createCard, createChip, createEmpty, createEventList, createMetric, createTable } from '../../components/index.js';
import { createDiagnosis, demoTime, useStyle } from '../overview/shared.js';
import {
  analyzeHops, buildTimeline, confidenceInfo, filterEvents, filterIncidents, incidentDuration, dateMarks, dayKey, incidentFloor, incidentLevel, mergeOptions, timelinePos, worstIncidentLevel,
} from '../overview/logic.js';

const STATUS_FILTERS = [{ id: '', label: 'Alle' }, { id: 'open', label: 'Offen' }, { id: 'closed', label: 'Behoben' }];
const SEVERITIES = [{ id: '', label: 'Alle Schweregrade' }, { id: 'critical', label: 'Kritisch' }, { id: 'warning', label: 'Warnung' }, { id: 'info', label: 'Info' }];
const TRIGGERS = { anomaly: 'bei Auffälligkeit', command: 'auf Befehl', manual: 'von Hand' };

let s = null;

function detailId(ctx) { return ctx.route.params[0] || null; }
/** Störungs-IDs sind ganze Zahlen; alles andere ist sofort „nicht gefunden“ (kein 422 vom Server). */
function validId(id) { return /^\d+$/.test(String(id)); }

function enc(v) { return encodeURIComponent(v); }

export default {
  title: 'Störungen',
  ranges: true,
  fixtures: 'incidents',

  sources(ctx) {
    const id = detailId(ctx);
    if (id) return validId(id) ? { incident: `/api/v2/incidents/${enc(id)}` } : {};
    const q = ctx.route.query;
    const r = enc(ctx.range);
    const ev = [`range=${r}`, 'limit=300'];
    if (q.sev) ev.push(`severity=${enc(q.sev)}`);
    if (q.cat) ev.push(`category=${enc(q.cat)}`);
    if (q.dev) ev.push(`device=${enc(q.dev)}`);
    if (q.floor) ev.push(`floor=${enc(q.floor)}`);
    return {
      incidents: `/api/v2/incidents?range=${r}${q.status ? `&status=${enc(q.status)}` : ''}`,
      events: `/api/v2/events?${ev.join('&')}`,
    };
  },

  mount(el, ctx) {
    useStyle('/static/js/pages/overview/overview.css');
    useStyle('/static/js/pages/incidents/incidents.css');
    el.classList.add('pg-incidents');
    s = { el, ctx, opts: { category: [], device_name: [], floor: [] } };
    build(ctx);
  },

  route(ctx) {
    const wasDetail = s && s.mode === 'detail';
    const isDetail = !!detailId(ctx);
    s.ctx = ctx;
    if (wasDetail || isDetail || s.viewKey !== viewKey(ctx)) build(ctx);
  },

  update(data, meta, ctx) {
    if (!s) return;
    s.ctx = ctx;
    if (s.mode === 'detail') { if (validId(detailId(ctx))) renderDetail(demoTime(data.incident), meta.errors.incident); }
    else {
      const sub = RANGE_LABELS[ctx.range] || ctx.range;
      s.listCard.update({ subtitle: sub }); s.evCard.update({ subtitle: sub });
      renderList(demoTime(data.incidents), meta.errors.incidents);
      renderEvents(demoTime(data.events), meta.errors.events);
    }
  },

  unmount() { s = null; },   // Titel setzt die Hülle beim nächsten Seitenaufbau
};

function viewKey(ctx) { const q = ctx.route.query; return [detailId(ctx), q.status, q.sev, q.cat, q.dev, q.floor, q.tab].join('|'); }

const TITLE_SUFFIX = ' · NightmareCatcher';

function build(ctx) {
  s.viewKey = viewKey(ctx);
  s.el.replaceChildren();
  // Titel bei jedem Wechsel zurücksetzen; die Detailansicht setzt ihn nach dem Laden.
  document.title = (detailId(ctx) ? `Störung ${detailId(ctx)}` : 'Störungen') + TITLE_SUFFIX;
  if (detailId(ctx)) buildDetail(ctx); else buildList(ctx);
  if (!detailId(ctx) && ctx.route.query.tab === 'events') requestAnimationFrame(() => s && s.evCard && s.evCard.el.scrollIntoView({ block: 'start' }));
}

function offline(err, what) {
  if (!err) return null;
  if (err.status === 0) return createEmpty({ icon: 'offline', title: 'Keine Verbindung zum Server', text: `${what} erscheinen wieder, sobald der Server erreichbar ist.`, compact: true }).el;
  if (err.unauthorized) return createEmpty({ icon: 'error', title: 'Anmeldung nötig', compact: true }).el;
  return null;
}

// =====================================================================================
// Liste
// =====================================================================================

function buildList(ctx) {
  s.mode = 'list';
  const q = ctx.route.query;
  const statusBtns = h('div', { class: 'range', role: 'group', 'aria-label': 'Status' }, STATUS_FILTERS.map(f => h('button', {
    type: 'button', class: 'range__btn', 'aria-pressed': String((q.status || '') === f.id),
    onclick: () => ctx.setQuery({ status: f.id || null }),
  }, f.label)));

  s.table = createTable({
    columns: [
      { key: 'status', label: 'Status', sortValue: r => (r.status === 'open' ? 0 : 1), format: (v, r) => createChip({ level: incidentLevel(r), label: r.status === 'open' ? 'Offen' : 'Behoben' }).el },
      { key: 'title', label: 'Störung', format: (v, r) => h('span', { class: 'pg-incidents-title' }, h('b', null, r.title), incidentFloor(r) ? h('span', { class: 'muted' }, ` · ${incidentFloor(r)}`) : null) },
      { key: 'opened_ts', label: 'Beginn', format: v => fmtDateTime(v) },
      { key: 'duration', label: 'Dauer', align: 'right', sortValue: r => incidentDuration(r), format: (v, r) => fmtDuration(incidentDuration(r)) },
      { key: 'confidence', label: 'Sicherheit', align: 'right', format: (v) => { const ci = confidenceInfo(v); return ci ? `${ci.label} (${ci.pct} %)` : DASH; } },
      { key: 'event_count', label: 'Ereignisse', align: 'right' },
    ],
    rows: [], sort: { key: 'opened_ts', dir: 'desc' }, maxHeight: 420,
    onRowClick: r => ctx.navigate('incidents', [r.id], { range: ctx.range }),
    empty: 'Keine Störungen im gewählten Zeitraum',
  });
  s.listBody = h('div');
  s.listCard = createCard({ title: 'Störungsfälle', subtitle: RANGE_LABELS[ctx.range] || ctx.range, actions: [statusBtns], body: s.listBody });

  // Ereignisse mit Filtern
  const sel = (name, label, options, value) => h('label', { class: 'pg-incidents-filter' },
    h('span', { class: 'sr-only' }, label),
    h('select', { 'aria-label': label, onchange: e => ctx.setQuery({ [name]: e.target.value || null }) },
      options.map(o => h('option', { value: o.id, selected: o.id === (value || '') }, o.label))));
  s.filterBar = h('div', { class: 'pg-incidents-filters' });
  s.renderFilters = () => {
    const opt = (all, list, fmt = x => x) => [{ id: '', label: all }, ...list.map(x => ({ id: x, label: fmt(x) }))];
    const active = ['sev', 'cat', 'dev', 'floor'].some(k => q[k]);
    replace(s.filterBar,
      sel('sev', 'Schweregrad', SEVERITIES, q.sev),
      sel('cat', 'Kategorie', opt('Alle Kategorien', s.opts.category, categoryLabel), q.cat),
      sel('dev', 'Gerät', opt('Alle Geräte', s.opts.device_name), q.dev),
      sel('floor', 'Etage', opt('Alle Etagen', s.opts.floor), q.floor),
      active ? h('button', { type: 'button', class: 'btn btn--flat', onclick: () => ctx.setQuery({ sev: null, cat: null, dev: null, floor: null }) }, 'Filter zurücksetzen') : null);
  };
  s.renderFilters();
  s.events = createEventList({ limit: 300, maxHeight: 560, empty: { title: 'Keine Ereignisse', text: 'Für Zeitraum und Filter gibt es keine Ereignisse.', icon: 'ok' } });
  s.evBody = h('div', null, s.events.el);
  s.evCard = createCard({ title: 'Ereignisse', subtitle: RANGE_LABELS[ctx.range] || ctx.range, body: [s.filterBar, s.evBody] });

  s.el.append(
    pageHeader('Störungen', 'Zusammengehörige Ereignisse mit Ursache und Belegen'),
    h('div', { class: 'grid' }, h('div', { class: 'span-12' }, s.listCard.el)),
    h('div', { class: 'grid' }, h('div', { class: 'span-12', id: 'events' }, s.evCard.el)),
  );
}

function renderList(data, err) {
  const off = offline(err, 'Störungen');
  if (off) { replace(s.listBody, off); s.listCard.update({ status: null }); return; }
  if (err && err.notImplemented) {
    replace(s.listBody, createEmpty({ icon: 'soon', compact: true, title: 'Störungsfälle folgen', text: 'Sobald die Diagnose-Engine läuft, bündelt sie zusammengehörige Ereignisse hier zu Störungen mit Ursache. Die einzelnen Ereignisse stehen schon unten.' }).el);
    s.listCard.update({ status: null });
    return;
  }
  const items = filterIncidents(data && data.items, s.ctx.route.query.status);
  const open = items.filter(i => i.status === 'open').length;
  s.listCard.update({ status: open ? { level: worstIncidentLevel(items.filter(i => i.status === 'open')), label: `${open} offen` } : { level: 'ok', label: 'Keine offen' } });
  if (!s.listBody.contains(s.table.el)) replace(s.listBody, s.table.el);
  s.table.update({ rows: items });
}

function renderEvents(data, err) {
  const off = offline(err, 'Ereignisse');
  if (off) { replace(s.evBody, off); return; }
  if (!s.evBody.contains(s.events.el)) replace(s.evBody, s.events.el);
  const q = s.ctx.route.query;
  const evs = filterEvents(data || [], { severity: q.sev, category: q.cat, device: q.dev, floor: q.floor });
  const before = JSON.stringify(s.opts);
  for (const k of ['category', 'device_name', 'floor']) s.opts[k] = mergeOptions(s.opts[k], data || [], k);
  for (const [k, v] of [['category', q.cat], ['device_name', q.dev], ['floor', q.floor]]) if (v && !s.opts[k].includes(v)) s.opts[k] = mergeOptions(s.opts[k], [{ [k]: v }], k);
  if (JSON.stringify(s.opts) !== before) s.renderFilters();
  s.evCard.update({ status: { level: 'unknown', label: `${evs.length}${evs.length >= 300 ? '+' : ''} ${evs.length === 1 ? 'Ereignis' : 'Ereignisse'}`, title: 'Anzahl im Zeitraum' } });
  s.events.update({ events: evs });
}

// =====================================================================================
// Detail
// =====================================================================================

function buildDetail(ctx) {
  s.mode = 'detail';
  const back = h('a', { class: 'pg-incidents-back', href: `#/incidents${ctx.range ? `?range=${enc(ctx.range)}` : ''}` }, '‹ Alle Störungen');
  s.head = h('div', { class: 'pg-incidents-head' });
  s.diag = createDiagnosis({ showIncidentLink: false });
  s.diagCard = createCard({ title: 'Ursache', body: s.diag.el });
  s.factsBody = h('div', { class: 'metrics pg-incidents-facts' });
  s.factsCard = createCard({ title: 'Kennzahlen', body: s.factsBody });
  s.tlBody = h('div');
  s.tlCard = createCard({ title: 'Zeitachse', subtitle: 'Beginn, Ereignisse, Traceroutes, Ende', body: s.tlBody });
  s.trBody = h('div', { class: 'stack' });
  s.trCard = createCard({ title: 'Traceroutes', subtitle: 'Weg der Pakete von den betroffenen Geräten', body: s.trBody });
  s.devEvents = createEventList({ limit: 500, maxHeight: 480, empty: { title: 'Keine Ereignisse', text: 'Diese Störung enthält keine Ereignisse.', icon: 'empty' } });
  s.devEvCard = createCard({ title: 'Ereignisse dieser Störung', body: s.devEvents.el });
  s.detailMain = h('div', null,
    h('div', { class: 'grid' }, h('div', { class: 'span-8 pg-incidents-col' }, s.diagCard.el), h('div', { class: 'span-4 pg-incidents-col' }, s.factsCard.el)),
    h('div', { class: 'grid' }, h('div', { class: 'span-12' }, s.tlCard.el)),
    h('div', { class: 'grid' }, h('div', { class: 'span-6 pg-incidents-col' }, s.trCard.el), h('div', { class: 'span-6 pg-incidents-col' }, s.devEvCard.el)));
  s.detailMsg = h('div');
  s.el.append(h('div', { class: 'pg-incidents-top' }, back), s.head, s.detailMsg, s.detailMain);
  replace(s.head, pageHeader(`Störung ${detailId(ctx)}`, 'Lädt …'));
  if (!validId(detailId(ctx))) renderDetail(null, { status: 404, message: 'Ungültige Störungsnummer' });
}

function renderDetail(inc, err) {
  const msg = offline(err, 'Die Störung')
    || (err && (err.status === 404 || err.status === 422) ? createEmpty({ icon: 'empty', title: 'Störung nicht gefunden', text: 'Vielleicht wurde sie beim Aufräumen alter Daten gelöscht.', action: { label: 'Zur Liste', onClick: () => s.ctx.navigate('incidents') } }).el : null)
    || (err && err.notImplemented ? createEmpty({ icon: 'soon', title: 'Störungsfälle folgen', text: 'Die Detailansicht füllt sich, sobald die Diagnose-Engine Störungen anlegt.' }).el : null)
    || (err ? createEmpty({ icon: 'error', title: 'Störung konnte nicht geladen werden', text: err.message }).el : null);
  if (msg || !inc) {
    const missing = err && (err.status === 404 || err.status === 422);
    document.title = (missing ? 'Störung nicht gefunden' : 'Störungen') + TITLE_SUFFIX;
    if (missing) replace(s.head, pageHeader('Störung nicht gefunden', ''));
    s.detailMain.hidden = true;
    replace(s.detailMsg, msg || createEmpty({ icon: 'empty', title: 'Keine Daten' }).el);
    return;
  }
  s.detailMain.hidden = false; s.detailMsg.replaceChildren();
  document.title = `${inc.title}${TITLE_SUFFIX}`;

  const lvl = incidentLevel(inc);
  const dur = incidentDuration(inc);
  const span = inc.closed_ts != null ? `${fmtDateTime(inc.opened_ts)} bis ${fmtTime(inc.closed_ts)}` : `seit ${fmtDateTime(inc.opened_ts)}`;
  replace(s.head, h('div', { class: 'page-head pg-incidents-headrow' },
    h('h1', null, inc.title),
    createChip({ level: lvl, label: inc.status === 'open' ? 'Offen' : 'Behoben' }).el,
    h('span', { class: 'page-head__sub' }, `${span} · ${fmtDuration(dur)}`)));

  // Ursache
  // Ohne eigenen Befund gilt die Ampel des Falls (inc.level: ok | warning | critical).
  const d = inc.diagnosis || { level: inc.level || (inc.status === 'open' ? 'warning' : 'ok'), text: inc.title, confidence: inc.confidence, cause_rule: inc.cause_rule, affected: [], evidence: [] };
  s.diag.update(inc.status === 'closed' ? { ...d, since_ts: null } : d, { note: inc.cause_rule ? `Regel: ${inc.cause_rule}` : '' });
  const ci = confidenceInfo(d.confidence ?? inc.confidence);
  s.diagCard.update({ status: ci ? { level: ci.pct >= 75 ? 'ok' : ci.pct >= 50 ? 'info' : 'unknown', label: `Sicherheit ${ci.label}` } : null });

  // Kennzahlen
  const scope = inc.scope || {};
  const where = [incidentFloor(inc), ...(Array.isArray(scope.devices) ? scope.devices : [])].filter(Boolean).join(', ');
  const sevCount = (inc.events || []).reduce((acc, e) => { acc[e.severity] = (acc[e.severity] || 0) + 1; return acc; }, {});
  replace(s.factsBody,
    createMetric({ label: 'Dauer', value: fmtDuration(dur), size: 'sm', hint: inc.status === 'open' ? 'läuft noch' : 'abgeschlossen' }).el,
    createMetric({ label: 'Ereignisse', value: inc.event_count ?? (inc.events || []).length, size: 'sm', hint: sevCount.critical ? `${sevCount.critical} kritisch` : null, level: sevCount.critical ? 'error' : null }).el,
    createMetric({ label: 'Sicherheit', value: ci ? ci.pct : null, unit: '%', size: 'sm', hint: ci ? ci.label : 'unbekannt' }).el,
    createMetric({ label: 'Traceroutes', value: (inc.traceroutes || []).length, size: 'sm' }).el,
    where ? h('div', { class: 'pg-incidents-where' }, h('span', { class: 'metric__label' }, 'Bereich'), h('span', null, where)) : null);

  renderTimeline(inc);
  renderTraceroutes(inc.traceroutes || []);
  s.devEvents.update({ events: [...(inc.events || [])].sort((a, b) => b.ts - a.ts) });
}

function renderTimeline(inc) {
  const tl = buildTimeline(inc);
  if (!tl.length) { replace(s.tlBody, createEmpty({ compact: true, title: 'Keine Zeitpunkte' }).el); return; }
  const from = inc.opened_ts ?? tl[0].ts;
  const to = Math.max(inc.closed_ts ?? Date.now() / 1000, tl[tl.length - 1].ts, from + 60);

  // Zeitleiste mit Punkten je Ereignis
  const strip = h('div', { class: 'pg-incidents-strip', role: 'img', 'aria-label': `Zeitleiste von ${fmtTime(from)} bis ${inc.closed_ts != null ? fmtTime(to) : 'jetzt'}, ${tl.length} Einträge` },
    h('div', { class: `pg-incidents-strip__bar${inc.closed_ts == null ? ' is-open' : ''}` }),
    tl.filter(x => x.kind === 'event' || x.kind === 'traceroute').map((x) => {
      const lvl = x.kind === 'event' ? severityLevel(x.item.severity) : 'info';
      const label = x.kind === 'event' ? `${fmtTime(x.ts)} ${categoryLabel(x.item.category)}${x.item.device_name ? ` · ${x.item.device_name}` : ''}` : `${fmtTime(x.ts)} Traceroute ${x.item.device_name} → ${x.item.target}`;
      return h('span', { class: `pg-incidents-strip__dot pg-incidents-strip__dot--${lvl}${x.kind === 'traceroute' ? ' is-tr' : ''}`, style: { left: `${timelinePos(x.ts, from, to)}%` }, title: label });
    }));
  const endLabel = dayKey(to) === dayKey(from) ? fmtTime(to) : fmtDateTime(to);
  const axis = h('div', { class: 'pg-incidents-axis' }, h('span', null, fmtDateTime(from)), h('span', null, inc.closed_ts != null ? endLabel : 'jetzt'));
  const marks = dateMarks(tl.map(x => x.ts));

  // Liste
  const list = h('ol', { class: 'pg-incidents-tl' }, tl.map((x, i) => {
    let lvl; let title; let text = null; let meta = null;
    if (x.kind === 'open') { lvl = 'warning'; title = 'Störung beginnt'; }
    else if (x.kind === 'close') { lvl = 'ok'; title = 'Störung beendet'; text = 'Keine passenden Auffälligkeiten mehr.'; }
    else if (x.kind === 'traceroute') {
      const t = x.item; const hops = analyzeHops(t.hops);
      const bad = hops.find(hp => hp.flag);
      lvl = 'info'; title = `Traceroute ${t.device_name} → ${t.target}`;
      text = `${hops.length} Sprünge${bad ? `, auffällig ab Sprung ${bad.hop} (${bad.ip || 'ohne Antwort'})` : ', unauffällig'}`;
      meta = TRIGGERS[t.trigger] || t.trigger;
    } else {
      const e = x.item; lvl = severityLevel(e.severity);
      title = [categoryLabel(e.category), e.device_name].filter(Boolean).join(' · ');
      text = e.message; meta = [severityLabel(e.severity), e.floor].filter(Boolean).join(' · ');
    }
    return h('li', { class: `pg-incidents-tl__item pg-incidents-tl__item--${lvl}`, 'data-kind': x.kind },
      // Datum dazu, sobald die Störung über Mitternacht geht (erster Eintrag und jeder Tageswechsel).
      h('time', { class: 'pg-incidents-tl__time', datetime: new Date(x.ts * 1000).toISOString() },
        marks[i] ? h('span', { class: 'pg-incidents-tl__date' }, fmtDate(x.ts)) : null,
        fmtTime(x.ts, { seconds: true })),
      h('span', { class: 'pg-incidents-tl__mark', 'aria-hidden': 'true' }),
      h('div', { class: 'pg-incidents-tl__body' },
        h('div', { class: 'pg-incidents-tl__title' }, title),
        text ? h('div', { class: 'pg-incidents-tl__text' }, text) : null,
        meta ? h('div', { class: 'pg-incidents-tl__meta' }, meta) : null));
  }));
  replace(s.tlBody, strip, axis, list);
}

function renderTraceroutes(trs) {
  s.trCard.update({ status: trs.length ? null : { level: 'unknown', label: 'Keine' } });
  if (!trs.length) {
    replace(s.trBody, createEmpty({ compact: true, icon: 'empty', title: 'Keine Traceroutes', text: 'Agenten schicken eine Traceroute bei Auffälligkeiten oder wenn du „Jetzt ruckelt es“ drückst.' }).el);
    return;
  }
  replace(s.trBody, [...trs].sort((a, b) => a.ts - b.ts).map((t) => {
    const hops = analyzeHops(t.hops);
    const flagText = { timeout: 'keine Antwort', loss: 'Verlust', jump: 'Verzögerung' };
    const table = createTable({
      columns: [
        { key: 'hop', label: '#', align: 'right', sortable: false },
        { key: 'ip', label: 'Adresse', sortable: false, format: (v, r) => h('span', null, v || '*', r.host ? h('span', { class: 'muted' }, ` ${r.host}`) : null) },
        { key: 'avg', label: 'Ø', align: 'right', sortable: false, format: v => (v == null ? DASH : fmtMs(v)) },
        { key: 'max', label: 'Max', align: 'right', sortable: false, format: v => (v == null ? DASH : fmtMs(v)) },
        { key: 'lost', label: 'Verlust', align: 'right', sortable: false, format: (v, r) => (r.total ? `${fmtNumber(v)}/${fmtNumber(r.total)}` : DASH) },
        { key: 'flag', label: '', sortable: false, format: v => (v ? createChip({ level: v === 'jump' ? 'warning' : 'error', label: flagText[v] }).el : '') },
      ],
      rows: hops, rowKey: 'hop', maxHeight: 0, empty: 'Keine Sprünge übermittelt',
    });
    return h('section', { class: 'pg-incidents-tr' },
      h('div', { class: 'pg-incidents-tr__head' },
        h('b', null, `${t.device_name} → ${t.target}`),
        h('span', { class: 'muted' }, `${fmtDateTime(t.ts)} · ${TRIGGERS[t.trigger] || t.trigger}`)),
      table.el);
  }));
}
