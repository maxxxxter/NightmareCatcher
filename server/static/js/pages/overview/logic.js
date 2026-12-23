// Reine Hilfsfunktionen für Übersicht und Störungen (P6), ohne DOM und ohne Imports,
// damit sie unter Node testbar sind (tests/ui_p6/).

/** Anker der Beispieldaten in dev/fixtures/overview.json und incidents.json (Unix-Sekunden). */
export const DEMO_ANCHOR = 1766500100;

const TS_KEY = /^(ts|.+_ts|first_seen|last_seen)$/;

/**
 * Verschiebt alle Zeitstempel (ts, *_ts) eines Objekts um offset Sekunden (an Ort und Stelle).
 * Nur für den Demo-Modus, damit Beispieldaten „gerade eben“ statt „vor 2 Wochen“ zeigen.
 */
export function shiftTimestamps(obj, offset) {
  if (obj == null || typeof obj !== 'object' || !offset) return obj;
  if (Array.isArray(obj)) { for (const x of obj) shiftTimestamps(x, offset); return obj; }
  for (const [k, v] of Object.entries(obj)) {
    if (typeof v === 'number' && TS_KEY.test(k)) obj[k] = v + offset;
    else if (v && typeof v === 'object') shiftTimestamps(v, offset);
  }
  return obj;
}

/** Konfidenz 0..1 → { pct, label } („hoch“ ab 75 %, „mittel“ ab 50 %, sonst „gering“). */
export function confidenceInfo(c) {
  if (c == null || !isFinite(c)) return null;
  const pct = Math.round(Math.max(0, Math.min(1, c)) * 100);
  const label = pct >= 75 ? 'hoch' : pct >= 50 ? 'mittel' : 'gering';
  return { pct, label };
}

/** Dauer einer Störung in Sekunden (offen: bis jetzt). */
export function incidentDuration(inc, nowSec = Date.now() / 1000) {
  if (!inc || inc.opened_ts == null) return null;
  const end = inc.closed_ts ?? nowSec;
  return Math.max(0, end - inc.opened_ts);
}

/** Etage(n) einer Störung als Text: scope.floor oder scope.floors (kommagetrennt), sonst ''. */
export function incidentFloor(inc) {
  const sc = (inc && inc.scope) || {};
  if (sc.floor) return String(sc.floor);
  return Array.isArray(sc.floors) ? sc.floors.filter(Boolean).join(', ') : '';
}

/** Schlimmste Stufe mehrerer Störungen (error vor warning vor ok). */
export function worstIncidentLevel(list) {
  const lv = (list || []).map(incidentLevel);
  return lv.includes('error') ? 'error' : lv.includes('warning') ? 'warning' : lv.length ? 'ok' : 'unknown';
}

/** Stufe einer Störung für die Anzeige: offen → warning (ab Konfidenz 0,75 mit Schwere error, wenn level gesetzt), zu → ok. */
export function incidentLevel(inc) {
  if (!inc) return 'unknown';
  if (inc.status === 'closed') return 'ok';
  if (inc.level === 'critical' || inc.level === 'error') return 'error';
  return 'warning';
}

/**
 * Die am stärksten ausgelasteten Uplinks für die Tacho-Reihe „Interner Verkehr“.
 * Sortierung: Auslastung absteigend, Einträge ohne Prozent danach nach höchster Rate.
 */
export function topUplinks(items, n = 4) {
  const list = (items || []).filter(it => it && (it.is_uplink || it.port_idx == null));
  const peak = it => Math.max(it.rx_bps ?? 0, it.tx_bps ?? 0);
  return [...list].sort((a, b) => {
    const pa = a.utilization_pct, pb = b.utilization_pct;
    const ha = pa != null && isFinite(pa), hb = pb != null && isFinite(pb);
    if (ha && hb && pb !== pa) return pb - pa;
    if (ha !== hb) return ha ? -1 : 1;
    return peak(b) - peak(a);
  }).slice(0, n);
}

/** Veralteter Durchsatz-Eintrag: Ampel „unknown“, aber noch eine Auslastung (wie isStale in core/format.js). */
function staleItem(it) {
  if (!it || String(it.level || '').toLowerCase() !== 'unknown') return false;
  return it.utilization_pct != null && isFinite(it.utilization_pct);
}

/**
 * Status der Karte „Interner Verkehr“ aus den gezeigten Uplinks: kritisch vor Warnung
 * vor veraltet; „Normal“ nur, wenn alle Werte aktuell und in Ordnung sind.
 * → { level, label, title? }
 */
export function trafficStatus(items) {
  const lv = (items || []).map(it => String((it && it.level) || '').toLowerCase());
  if (lv.some(l => l === 'critical' || l === 'error')) return { level: 'error', label: 'Überlastet' };
  if (lv.some(l => l === 'warning' || l === 'warn')) return { level: 'warning', label: 'Hoch ausgelastet' };
  const stale = (items || []).filter(staleItem).length;
  if (stale) return { level: 'unknown', label: 'Daten veraltet', title: `${stale} von ${items.length} Werten sind veraltet.` };
  return { level: 'ok', label: 'Normal' };
}

/** Schlüssel eines Durchsatz-Eintrags (Gerät + Port). */
export function throughputKey(it) { return `${it.device_mac}|${it.port_idx ?? 'up'}`; }

/** Ereignisse clientseitig filtern (gleiches Verhalten wie /api/v2/events, für Beispieldaten). */
export function filterEvents(events, { severity, category, device, floor } = {}) {
  const sev = severity ? String(severity).split(',') : null;
  const cat = category ? String(category).split(',') : null;
  return (events || []).filter(e => (!sev || sev.includes(e.severity))
    && (!cat || cat.includes(e.category))
    && (!device || e.device_name === device)
    && (!floor || e.floor === floor));
}

/** Störungen nach Status filtern ('' = alle) und neueste zuerst sortieren. */
export function filterIncidents(items, status) {
  return (items || []).filter(i => !status || i.status === status)
    .sort((a, b) => (b.opened_ts ?? 0) - (a.opened_ts ?? 0));
}

/**
 * Traceroute auswerten: je Sprung Mittelwert, Min, Max, Verlust und ob hier die Latenz
 * sprunghaft steigt (≥ jumpMs über dem höchsten Mittelwert der vorigen Sprünge) oder Antworten fehlen.
 */
export function analyzeHops(hops, jumpMs = 20) {
  let prevMax = 0; // erster Sprung (meist das Gateway) zählt gegen 0 ms: WLAN-Verzögerung zeigt sich schon dort
  return (hops || []).map((hp) => {
    const rtts = (hp.rtt_ms || []);
    const ok = rtts.filter(v => v != null && isFinite(v));
    const total = rtts.length;
    const lost = total - ok.length;
    const avg = ok.length ? ok.reduce((s, v) => s + v, 0) / ok.length : null;
    const min = ok.length ? Math.min(...ok) : null;
    const max = ok.length ? Math.max(...ok) : null;
    let flag = null;
    if (total && lost === total) flag = 'timeout';
    else if (lost > 0) flag = 'loss';
    else if (avg != null && avg - prevMax >= jumpMs) flag = 'jump';
    if (avg != null) prevMax = Math.max(prevMax, avg);
    return { hop: hp.hop, ip: hp.ip ?? null, host: hp.host ?? null, avg, min, max, lost, total, flag };
  });
}

/**
 * Zeitachse einer Störung: Beginn, Ereignisse, Traceroutes, Ende; aufsteigend nach Zeit.
 * → [{ kind: 'open'|'event'|'traceroute'|'close', ts, item? }]
 */
export function buildTimeline(inc) {
  if (!inc) return [];
  const out = [];
  if (inc.opened_ts != null) out.push({ kind: 'open', ts: inc.opened_ts });
  for (const e of inc.events || []) out.push({ kind: 'event', ts: e.ts, item: e });
  for (const t of inc.traceroutes || []) out.push({ kind: 'traceroute', ts: t.ts, item: t });
  if (inc.closed_ts != null) out.push({ kind: 'close', ts: inc.closed_ts });
  const order = { open: 0, event: 1, traceroute: 1, close: 2 };
  return out.sort((a, b) => (a.ts - b.ts) || (order[a.kind] - order[b.kind]));
}

/** Lokaler Kalendertag eines Zeitstempels (Sekunden oder Millisekunden) als Schlüssel „JJJJ-M-T“. */
export function dayKey(ts) {
  if (ts == null || !isFinite(ts)) return null;
  const d = new Date(ts >= 1e12 ? ts : ts * 1000);
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
}

/**
 * Für eine aufsteigende Zeitachse: an welchen Einträgen das Datum stehen soll.
 * Liegt alles an einem Tag, nirgends; sonst beim ersten Eintrag und bei jedem Tageswechsel.
 * → boolean[] (gleiche Länge wie timestamps)
 */
export function dateMarks(timestamps) {
  const keys = (timestamps || []).map(dayKey);
  if (new Set(keys.filter(Boolean)).size <= 1) return keys.map(() => false);
  return keys.map((k, i) => k != null && (i === 0 || k !== keys[i - 1]));
}

/** Position 0..100 % eines Zeitpunkts auf der Zeitleiste [from, to]. */
export function timelinePos(ts, from, to) {
  if (to <= from) return 0;
  return Math.max(0, Math.min(100, ((ts - from) / (to - from)) * 100));
}

/** Eindeutige, sortierte Werte eines Felds (für Filterlisten), bisherige Werte bleiben erhalten. */
export function mergeOptions(prev, events, key) {
  const set = new Set(prev || []);
  for (const e of events || []) if (e && e[key]) set.add(e[key]);
  return [...set].sort((a, b) => String(a).localeCompare(String(b), 'de', { numeric: true }));
}
