// Formatierung und Beschriftungen (B2). Alle Zeitstempel der API sind Unix-Sekunden;
// Werte ab 1e12 werden als Millisekunden erkannt.

const LOCALE = 'de-DE';

/** HTML-Escaping für die seltenen Fälle, in denen doch innerHTML gebaut wird. */
export function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export const DASH = '–';

export function toDate(ts) {
  if (ts == null || ts === '') return null;
  if (ts instanceof Date) return ts;
  const n = Number(ts);
  return new Date(n >= 1e12 ? n : n * 1000);
}

export function fmtTime(ts, { seconds = false } = {}) {
  const d = toDate(ts); if (!d) return DASH;
  return d.toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit', ...(seconds ? { second: '2-digit' } : {}) });
}

export function fmtDate(ts) {
  const d = toDate(ts); if (!d) return DASH;
  return d.toLocaleDateString(LOCALE, { day: '2-digit', month: '2-digit', year: 'numeric' });
}

/** „Heute 20:14“, „Gestern 07:02“, sonst „21.12. 20:14“. */
export function fmtDateTime(ts, now = Date.now()) {
  const d = toDate(ts); if (!d) return DASH;
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(new Date(now)) - day(d)) / 86400000);
  const t = fmtTime(d);
  if (diff === 0) return `Heute ${t}`;
  if (diff === 1) return `Gestern ${t}`;
  return `${d.toLocaleDateString(LOCALE, { day: '2-digit', month: '2-digit' })} ${t}`;
}

/** „gerade eben“, „vor 5 min“, „vor 3 h“, „vor 2 T“. */
export function fmtRelative(ts, now = Date.now()) {
  const d = toDate(ts); if (!d) return DASH;
  const s = Math.round((now - d.getTime()) / 1000);
  if (s < 0) return 'gleich';
  if (s < 45) return 'gerade eben';
  if (s < 3600) return `vor ${Math.max(1, Math.round(s / 60))} min`;
  if (s < 86400) return `vor ${Math.round(s / 3600)} h`;
  return `vor ${Math.round(s / 86400)} T`;
}

/** Dauer in Sekunden: „45 s“, „12 min“, „3 h 20 min“, „2 T 4 h“. */
export function fmtDuration(seconds) {
  if (seconds == null || !isFinite(seconds)) return DASH;
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), mm = Math.floor((s % 3600) / 60);
  if (d > 0) return hh ? `${d} T ${hh} h` : `${d} T`;
  return mm ? `${hh} h ${mm} min` : `${hh} h`;
}

export function fmtNumber(v, digits = 0) {
  if (v == null || !isFinite(v)) return DASH;
  return Number(v).toLocaleString(LOCALE, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** Millisekunden: unter 10 mit einer Nachkommastelle. */
export function fmtMs(v) {
  if (v == null || !isFinite(v)) return DASH;
  return `${fmtNumber(v, v < 10 ? 1 : 0)} ms`;
}

export function fmtPercent(v, digits = 0) {
  if (v == null || !isFinite(v)) return DASH;
  return `${fmtNumber(v, digits)} %`;
}

/** Bit pro Sekunde: „940 Mbit/s“. */
export function fmtBps(v) {
  if (v == null || !isFinite(v)) return DASH;
  const units = ['bit/s', 'kbit/s', 'Mbit/s', 'Gbit/s'];
  let i = 0; let x = Number(v);
  while (x >= 1000 && i < units.length - 1) { x /= 1000; i += 1; }
  return `${fmtNumber(x, x < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
}

export function fmtBytes(v) {
  if (v == null || !isFinite(v)) return DASH;
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0; let x = Number(v);
  while (x >= 1000 && i < units.length - 1) { x /= 1000; i += 1; }
  return `${fmtNumber(x, x < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
}

export function fmtDbm(v) {
  if (v == null || !isFinite(v)) return DASH;
  return `${fmtNumber(v)} dBm`;
}

// ---------- Schweregrade und Status ----------

/** Einheitliche Stufen der Oberfläche: ok | warning | error | info | unknown. */
export const LEVELS = ['ok', 'warning', 'error', 'info', 'unknown'];

const SEVERITY_TO_LEVEL = { critical: 'error', error: 'error', warning: 'warning', warn: 'warning', info: 'info', ok: 'ok', good: 'ok' };
export function severityLevel(sev) { return SEVERITY_TO_LEVEL[String(sev || '').toLowerCase()] || 'unknown'; }

const SEVERITY_LABELS = { critical: 'Kritisch', error: 'Kritisch', warning: 'Warnung', info: 'Info' };
export function severityLabel(sev) { return SEVERITY_LABELS[String(sev || '').toLowerCase()] || 'Unbekannt'; }

const LEVEL_LABELS = { ok: 'In Ordnung', warning: 'Auffällig', error: 'Gestört', info: 'Info', unknown: 'Keine Daten' };
export function levelLabel(level) { return LEVEL_LABELS[level] || LEVEL_LABELS.unknown; }

/**
 * Veralteter Messwert: Server-Ampel „unknown“, aber eine Auslastung ist noch da
 * (/api/v2/lan/throughput lässt bei zu alten Uplink-Werten die letzte utilization_pct
 * stehen; ohne Link-Geschwindigkeit ist „unknown“ dagegen der Normalfall). Solche Werte
 * werden grau als „veraltet“ gezeigt und nie nach den Schwellen eingefärbt.
 * Akzeptiert API-Felder (utilization_pct) und Tacho-Felder (utilizationPct).
 */
export function isStale(item) {
  if (!item || String(item.level || '').toLowerCase() !== 'unknown') return false;
  const pct = item.utilization_pct ?? item.utilizationPct;
  return pct != null && isFinite(pct);
}

/** Stufe aus Prozentwert nach Vorgabe: ab 70 % warning, ab 90 % error. */
export function percentLevel(p, warnFrom = 70, errorFrom = 90) {
  if (p == null || !isFinite(p)) return 'unknown';
  if (p >= errorFrom) return 'error';
  if (p >= warnFrom) return 'warning';
  return 'ok';
}

// ---------- Kategorien ----------
// Einzige Quelle ist der Server (/api/v2/meta/categories, aus ncommon/categories.py).
// Die Liste hier ist nur der Rückfall, solange der Endpunkt fehlt.

// Rückfall, solange /api/v2/meta/categories nicht geladen ist (Quelle: common/ncommon/categories.py).
const FALLBACK_CATEGORIES = {
  packet_loss: 'Paketverlust', jitter: 'Jitter', disconnect: 'Verbindungsabbruch',
  wifi_signal: 'WLAN-Signal schwach', traceroute: 'Traceroute',
  port_errors: 'Port-Fehler', port_down: 'Port getrennt', port_speed: 'Link-Geschwindigkeit gefallen',
  device_offline: 'Gerät offline', lan_saturation: 'LAN-Auslastung', new_device: 'Neues Gerät',
  wifi_quality: 'WLAN-Qualität', wifi_congestion: 'WLAN-Auslastung', wifi_roaming: 'WLAN-Roaming',
  gateway_load: 'Router-Auslastung', gateway_reboot: 'Router-Neustart',
  wan_latency: 'Internet-Latenz', wan_status: 'WAN-Status', bridge_alert: 'Speed-Monitor-Meldung',
  speedtest: 'Speedtest (alt)',
  ping_timeout: 'Ping-Ausfall', ping_latency: 'Ping-Latenz',
  internet_ping_timeout: 'Internet-Ping: Zeitüberschreitung', internet_ping_latency: 'Internet-Ping: hohe Latenz',
  watch_timeout: 'Wächter: Ausfall', watch_latency: 'Wächter: Latenz',
  controller_log: 'UniFi-Log', controller_alarm: 'UniFi-Alarm', device_renamed: 'Namensänderung',
  diagnosis: 'Diagnose', user_marker: 'Marker', notify_failed: 'Benachrichtigung fehlgeschlagen', system: 'System',
};
let categories = { ...FALLBACK_CATEGORIES };
let categoriesLoaded = null;

/**
 * Lädt die Kategorie-Beschriftungen einmalig. Akzeptiert als Antwort
 * { "packet_loss": "Paketverlust", ... }, { categories: {...} } oder
 * [{ key|id|name, label }, ...].
 */
export function loadCategories(fetcher = (u) => fetch(u).then(r => (r.ok ? r.json() : null))) {
  if (!categoriesLoaded) {
    categoriesLoaded = Promise.resolve()
      .then(() => fetcher('/api/v2/meta/categories'))
      .then((data) => {
        const src = data && !Array.isArray(data) && data.categories ? data.categories : data;
        if (Array.isArray(src)) {
          for (const c of src) { const k = c.key || c.id || c.name; if (k && c.label) categories[k] = c.label; }
        } else if (src && typeof src === 'object') {
          for (const [k, v] of Object.entries(src)) categories[k] = typeof v === 'string' ? v : (v && v.label) || k;
        }
        return categories;
      })
      .catch(() => categories);
  }
  return categoriesLoaded;
}

export function categoryLabel(cat) {
  if (!cat) return DASH;
  return categories[cat] || String(cat).replace(/_/g, ' ');
}

const SOURCE_LABELS = { unifi: 'UniFi', agent: 'Agent', server: 'Server', user: 'Marker', bridge: 'Speed-Monitor', diagnosis: 'Diagnose' };
export function sourceLabel(src) { return SOURCE_LABELS[src] || src || DASH; }

const DEVICE_TYPE_LABELS = { usw: 'Switch', uap: 'Access Point', ugw: 'Router/Gateway', udm: 'Router/Gateway', uxg: 'Router/Gateway' };
export function deviceTypeLabel(t) { return DEVICE_TYPE_LABELS[t] || t || DASH; }

/** Zeitraum-Kürzel → Sekunden. */
export const RANGES = { '5m': 300, '1h': 3600, '24h': 86400, '7d': 604800, '30d': 2592000 };
export const RANGE_LABELS = { '5m': '5 Minuten', '1h': '1 Stunde', '24h': '24 Stunden', '7d': '7 Tage', '30d': '30 Tage' };
