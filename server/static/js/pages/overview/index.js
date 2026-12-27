// Seite „Übersicht“ (P6, F13): Diagnose in einem Satz mit Belegen, Ampel je Bereich,
// offene Störungen, Etagen, Tachos „Interner Verkehr“ und die letzten Ereignisse.
// Vertrag: siehe js/app.js. Daten: GET /api/v2/overview (P3), /api/v2/lan/throughput (P2),
// /api/v2/events und /api/health-summary (B1). Solange P2/P3 noch 501 liefern, zeigt die
// Seite die Grundampel aus /api/health-summary und Leerzustände.
import { h, replace } from '../../core/dom.js';
import { pageHeader } from '../../core/page.js';
import { fmtTime, fmtRelative, fmtNumber, deviceTypeLabel, levelLabel, DASH } from '../../core/format.js';
import { createCard, createLights, createEventList, createEmpty, createChip, createGauge } from '../../components/index.js';
import { getCapabilities } from '../../core/capabilities.js';
import { createDiagnosis, createMarkButton, demoTime, uiLevel, useStyle } from './shared.js';
import { confidenceInfo, incidentFloor, incidentLevel, topUplinks, throughputKey, trafficStatus, worstIncidentLevel } from './logic.js';

const AREA_LINKS = { agents: ['devices'], lan: ['network'], wlan: ['network'], gateway: ['network'], internet: null };
const AREA_DEFAULTS = [
  { area: 'agents', label: 'Agenten' }, { area: 'lan', label: 'LAN' }, { area: 'wlan', label: 'WLAN' },
  { area: 'gateway', label: 'Gateway' }, { area: 'internet', label: 'Internet-Kontext' },
];
const SOURCE_LABELS = { legacy: 'UniFi-Controller', integration: 'UniFi Integration API (nur Uplinks)' };

let s = null; // Zustand der eingehängten Seite

function sectionError(err, what) {
  if (!err) return null;
  if (err.status === 0) return createEmpty({ icon: 'offline', title: 'Keine Verbindung zum Server', text: `${what} kommen wieder, sobald der Server erreichbar ist.`, compact: true }).el;
  if (err.unauthorized) return createEmpty({ icon: 'error', title: 'Anmeldung nötig', text: `${what} sind geschützt.`, compact: true }).el;
  return null;
}

export default {
  title: 'Übersicht',
  ranges: false,
  fixtures: 'overview',

  sources() {
    return {
      overview: '/api/v2/overview',
      health: '/api/health-summary',
      lan: '/api/v2/lan/throughput?range=1h&scope=uplinks',
      events: '/api/v2/events?range=24h&limit=8',
    };
  },

  mount(el, ctx) {
    useStyle('/static/js/pages/overview/overview.css');
    const go = (page, params = [], query = {}) => ctx.navigate(page, params, query);

    const diag = createDiagnosis({ onIncident: id => go('incidents', [id]) });
    const mark = createMarkButton({ api: ctx.api, onDone: () => ctx.refresh() });
    const diagCard = createCard({ title: 'Diagnose', subtitle: 'Was gerade im Heimnetz los ist', status: { level: 'unknown', label: 'Lädt …' }, actions: [mark.el], body: [diag.el, mark.panel] });
    diagCard.el.classList.add('pg-overview-diagcard');

    const lights = createLights({ items: AREA_DEFAULTS.map(a => ({ id: a.area, label: a.label, level: 'unknown', detail: 'Lädt …' })) });
    const areaCard = createCard({ title: 'Bereiche', subtitle: 'Ampel je Bereich', body: lights.el });

    const incBody = h('div');
    const incCard = createCard({ title: 'Offene Störungen', body: incBody, footer: h('a', { href: '#/incidents' }, 'Alle Störungen und Ereignisse') });

    const floorBody = h('div', { class: 'pg-overview-floors' });
    const floorCard = createCard({ title: 'Etagen', subtitle: 'Geräte und Probleme je Etage', body: floorBody });

    const gaugeRow = h('ul', { class: 'pg-overview-gauges', 'aria-label': 'Tachos interner Verkehr' });
    const gaugeEmpty = h('div');
    const trafficCard = createCard({
      title: 'Interner Verkehr', subtitle: 'Am stärksten ausgelastete Uplinks im Heimnetz',
      body: [gaugeRow, gaugeEmpty], footer: h('span', null, h('span', { class: 'pg-overview-src' }), ' ', h('a', { href: '#/network' }, 'Alle Switches und Access Points')),
    });

    const events = createEventList({ limit: 8, maxHeight: 0, onClick: () => go('incidents', [], { tab: 'events' }), empty: { title: 'Keine Ereignisse', text: 'In den letzten 24 Stunden ist nichts passiert.', icon: 'ok' } });
    const evCard = createCard({ title: 'Letzte Ereignisse', subtitle: '24 Stunden', body: events.el, footer: h('a', { href: '#/incidents?tab=events' }, 'Alle Ereignisse mit Filtern') });

    el.append(
      pageHeader('Übersicht', 'Was gerade im Heimnetz los ist'),
      h('div', { class: 'grid' },
        h('div', { class: 'span-8 pg-overview-col' }, diagCard.el),
        h('div', { class: 'span-4 pg-overview-col' }, areaCard.el)),
      h('div', { class: 'grid' }, h('div', { class: 'span-12' }, trafficCard.el)),
      h('div', { class: 'grid' },
        h('div', { class: 'span-6 pg-overview-col' }, incCard.el),
        h('div', { class: 'span-6 pg-overview-col' }, floorCard.el)),
      h('div', { class: 'grid' }, h('div', { class: 'span-12' }, evCard.el)),
    );
    el.classList.add('pg-overview');

    s = { ctx, go, diag, diagCard, lights, incBody, incCard, floorBody, floorCard, gaugeRow, gaugeEmpty, trafficCard, gauges: new Map(), events, evCard };
  },

  update(data, meta, ctx) {
    if (!s) return;
    s.ctx = ctx;
    const ov = demoTime(data.overview);
    const ovErr = meta.errors.overview;
    renderDiagnosis(ov, ovErr, data.health, meta.errors.health);
    renderAreas(ov, ovErr);
    renderIncidents(ov, ovErr);
    renderFloors(ov, ovErr);
    renderTraffic(demoTime(data.lan), meta.errors.lan);
    const evErr = meta.errors.events;
    const evNote = sectionError(evErr, 'Ereignisse');
    if (evNote) s.evCard.setBody(evNote);
    else { if (!s.evCard.body.contains(s.events.el)) s.evCard.setBody(s.events.el); s.events.update({ events: demoTime(data.events) || [] }); }
  },

  unmount() {
    if (s) for (const g of s.gauges.values()) g.gauge.destroy();
    s = null;
  },
};

// ---------- Diagnose ----------

function renderDiagnosis(ov, err, health, healthErr) {
  const off = sectionError(err, 'Die Diagnose und alle Werte');
  if (off) { s.diagCard.update({ status: { level: 'unknown', label: 'Keine Daten' } }); s.diag.update(null, { note: err.status === 0 ? 'Keine Verbindung zum Server.' : 'Anmeldung nötig.' }); return; }
  if (ov && ov.diagnosis) {
    const lvl = uiLevel(ov.diagnosis.level);
    s.diagCard.update({ status: { level: lvl, label: lvl === 'ok' ? 'Alles in Ordnung' : levelLabel(lvl) }, subtitle: `Stand ${fmtTime(ov.ts)}` });
    s.diag.update(ov.diagnosis);
    return;
  }
  // Rückfall: Diagnose-Engine (P3) noch nicht da → Grundampel aus /api/health-summary.
  if (health && !healthErr) {
    const lvl = uiLevel(health.level);
    const reasons = health.reasons || [];
    const text = lvl === 'ok' ? 'Gerade alles in Ordnung' : `Auffällig: ${reasons[0] || 'Details in den Ereignissen'}`;
    s.diagCard.update({ status: { level: lvl, label: lvl === 'ok' ? 'Alles in Ordnung' : levelLabel(lvl) }, subtitle: `Stand ${fmtTime(health.ts)}` });
    s.diag.update({ level: health.level, text, evidence: reasons.map(r => ({ kind: 'hint', text: r })) },
      { note: err && err.notImplemented ? 'Grundampel aus den Messwerten. Die Diagnose mit Ursache und Belegen erscheint hier, sobald die Diagnose-Engine läuft.' : '' });
    return;
  }
  s.diagCard.update({ status: { level: 'unknown', label: 'Keine Daten' } });
  // Stufe 1 (P15-Wunsch): Hier misst der PC selbst, Agenten gibt es nicht.
  const local = (getCapabilities() || {}).stage === 'local';
  s.diag.update(null, { note: local
    ? 'Noch keine Messwerte. Die Messung an diesem PC startet gleich nach dem Start; sie lässt sich unter Einstellungen → Messung und Schwellwerte prüfen.'
    : 'Noch keine Messwerte. Läuft mindestens ein Agent, oder misst der Server selbst?' });
}

// ---------- Bereiche ----------

function renderAreas(ov, err) {
  const byArea = new Map(((ov && ov.areas) || []).map(a => [a.area, a]));
  const pending = err && err.notImplemented;
  s.lights.update({
    items: AREA_DEFAULTS.map((d) => {
      const a = byArea.get(d.area);
      const lvl = a ? uiLevel(a.level) : 'unknown';
      const link = AREA_LINKS[d.area];
      return {
        id: d.area, label: (a && a.label) || d.label, level: lvl,
        detail: a ? (a.reason || levelLabel(lvl)) : (pending ? 'kommt mit der Diagnose' : 'keine Daten'),
        onClick: link ? () => s.go(...link) : null,
      };
    }),
  });
}

// ---------- Offene Störungen ----------

function renderIncidents(ov, err) {
  const off = sectionError(err, 'Störungen');
  if (off) { replace(s.incBody, off); s.incCard.update({ status: null }); return; }
  if (!ov) {
    replace(s.incBody, createEmpty({ icon: 'soon', compact: true, title: 'Störungsfälle folgen', text: 'Zusammengehörige Ereignisse werden zu Störungen gebündelt, sobald die Diagnose-Engine läuft. Bis dahin stehen alle Ereignisse unten.' }).el);
    s.incCard.update({ status: null });
    return;
  }
  const list = ov.open_incidents || [];
  s.incCard.update({ status: list.length ? { level: worstIncidentLevel(list), label: `${list.length} offen` } : { level: 'ok', label: 'Keine' } });
  if (!list.length) { replace(s.incBody, createEmpty({ icon: 'ok', compact: true, title: 'Keine offenen Störungen', text: 'Es läuft gerade nichts aus dem Ruder.' }).el); return; }
  replace(s.incBody, h('ul', { class: 'pg-overview-inc' }, list.map((inc) => {
    const ci = confidenceInfo(inc.confidence);
    const bits = [`seit ${fmtTime(inc.opened_ts)} (${fmtRelative(inc.opened_ts)})`, `${inc.event_count} ${inc.event_count === 1 ? 'Ereignis' : 'Ereignisse'}`];
    if (ci) bits.push(`Sicherheit ${ci.label}`);
    const floor = incidentFloor(inc);
    if (floor) bits.push(floor);
    return h('li', null, h('a', { class: 'pg-overview-inc__item', href: `#/incidents/${encodeURIComponent(inc.id)}` },
      createChip({ level: incidentLevel(inc), label: 'Offen' }).el,
      h('span', { class: 'pg-overview-inc__main' },
        h('span', { class: 'pg-overview-inc__title' }, inc.title),
        h('span', { class: 'pg-overview-inc__meta' }, bits.join(' · '))),
      h('span', { class: 'pg-overview-inc__go', 'aria-hidden': 'true' }, '›')));
  })));
}

// ---------- Etagen ----------

function renderFloors(ov, err) {
  const off = sectionError(err, 'Etagen');
  if (off) { replace(s.floorBody, off); return; }
  const floors = (ov && ov.floors) || [];
  if (!floors.length) {
    replace(s.floorBody, createEmpty({ icon: ov ? 'empty' : 'soon', compact: true, title: ov ? 'Keine Etagen zugeordnet' : 'Etagen folgen', text: ov ? 'Ordne Geräte in den Einstellungen einer Etage zu.' : 'Die Etagen-Ampel kommt mit der Diagnose-Engine.' }).el);
    return;
  }
  replace(s.floorBody, floors.map((f) => {
    const lvl = uiLevel(f.level);
    const counts = `${f.devices} ${f.devices === 1 ? 'Gerät' : 'Geräte'}${f.problems ? ` · ${f.problems} ${f.problems === 1 ? 'Problem' : 'Probleme'}` : ''}`;
    return h('button', { type: 'button', class: `pg-overview-floor pg-overview-floor--${lvl}`, onclick: () => s.go('devices', [], { floor: f.floor }), 'aria-label': `${f.floor}: ${levelLabel(lvl)}, ${counts}${f.reason ? `, ${f.reason}` : ''}` },
      h('span', { class: 'pg-overview-floor__head' }, h('span', { class: 'pg-overview-floor__name' }, f.floor), createChip({ level: lvl }).el),
      h('span', { class: 'pg-overview-floor__counts' }, counts),
      h('span', { class: 'pg-overview-floor__reason' }, f.reason || (lvl === 'ok' ? 'Alles ruhig' : DASH)));
  }));
}

// ---------- Interner Verkehr (Tachos) ----------

function renderTraffic(lan, err) {
  const srcEl = s.trafficCard.el.querySelector('.pg-overview-src');
  const off = sectionError(err, 'Durchsatzwerte');
  const items = lan && !err ? topUplinks(lan.items, 4) : [];
  if (off || !items.length) {
    for (const g of s.gauges.values()) g.gauge.destroy();
    s.gauges.clear(); s.gaugeRow.replaceChildren();
    s.trafficCard.update({ status: null });
    srcEl.textContent = '';
    replace(s.gaugeEmpty, off || createEmpty({
      icon: err && err.notImplemented ? 'soon' : 'empty', compact: true,
      title: 'Noch keine Durchsatzdaten',
      text: err && err.notImplemented
        ? 'Die Tachos zeigen die Auslastung der Uplinks von Switches und Access Points, sobald die UniFi-Abfrage läuft.'
        : 'Der UniFi-Controller liefert noch keine Raten. Ist die UniFi-Verbindung in den Einstellungen eingerichtet?',
    }).el);
    return;
  }
  s.gaugeEmpty.replaceChildren();
  srcEl.textContent = `Quelle: ${SOURCE_LABELS[lan.source] || 'UniFi'}, Stand ${fmtTime(lan.ts)}, Werte im Takt des Controllers (10 bis 30 s).`;

  const keys = items.map(throughputKey);
  for (const [k, g] of s.gauges) if (!keys.includes(k)) { g.gauge.destroy(); s.gauges.delete(k); }
  s.trafficCard.update({ status: trafficStatus(items) });

  const nodes = items.map((it) => {
    const k = throughputKey(it);
    let g = s.gauges.get(k);
    if (!g) {
      const gauge = createGauge({ size: 'm' });
      const btn = h('button', { type: 'button', class: 'pg-overview-gauge', onclick: () => s.go('network', [it.device_mac]) }, gauge.el);
      g = { gauge, btn, wrap: h('li', null, btn) }; s.gauges.set(k, g);
    }
    const link = it.link_mbps ? (it.link_mbps >= 1000 ? `${fmtNumber(it.link_mbps / 1000, it.link_mbps % 1000 ? 1 : 0)} Gbit/s` : `${fmtNumber(it.link_mbps)} Mbit/s`) : 'Link ?';
    const sub = [it.floor || deviceTypeLabel(it.device_type), link].filter(Boolean).join(' · ');
    g.gauge.configure({ label: it.device_name || it.device_mac, sublabel: sub });
    g.gauge.update({ utilizationPct: it.utilization_pct, rxBps: it.rx_bps, txBps: it.tx_bps, linkMbps: it.link_mbps, level: it.level });
    g.btn.title = `${deviceTypeLabel(it.device_type)} ${it.device_name || it.device_mac}: ${it.port_name || 'Uplink'} – Details auf der Seite Netz`;
    return g.wrap;
  });
  s.gaugeRow.replaceChildren(...nodes);
}
