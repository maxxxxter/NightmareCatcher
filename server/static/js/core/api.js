// API-Zugriff und zentraler Poller (B2).
//
// Es gibt genau einen Takt für die ganze Oberfläche. Die Hülle (app.js) sagt dem
// Poller, welche Quellen die aktuelle Seite braucht; der Poller holt sie parallel,
// liefert sie gesammelt an die Seite und pausiert, solange der Tab versteckt ist.
//
// Demo-Modus: Mit ?demo=1 in der Adresse beantwortet api.get() Anfragen aus
// /static/dev/fixtures/<name>.json, sofern eine Seite/Galerie diese Datei mit
// registerFixtures(name) angemeldet hat. Format der Datei: { "/api/v2/pfad": Antwort }.
//
// Standard-Header: api.setHeader('X-Admin-Password', wert) hängt den Header an jede
// folgende Anfrage; api.setHeader(name, null) entfernt ihn wieder. Mit
// api.setHeader(name, wert, { paths: ['/api/v2/admin/'] }) nur an Anfragen, deren Pfad
// mit einem der Präfixe beginnt (z. B. das Admin-Passwort nicht an jeden Poll).

export class ApiError extends Error {
  constructor(status, message, url, body) {
    super(message);
    this.name = 'ApiError';
    this.status = status;          // 0 = Netzwerkfehler
    this.url = url;
    this.body = body;
    this.notImplemented = status === 501;  // Endpunkt noch nicht gefüllt (siehe Konzept B1)
    this.unauthorized = status === 401 || status === 403;
    this.retryAfter = null;        // Sekunden aus Retry-After (z. B. bei 429)
  }
}

const defaultHeaders = new Map();   // name -> { value, paths: string[] | null }

/** Header für eine Adresse: nur die, deren Pfad-Präfixe passen (oder ohne Präfixe). */
export function headersFor(url, map = defaultHeaders) {
  let path = String(url);
  try { path = new URL(path, 'http://x').pathname; } catch { path = path.split('?')[0]; }
  const out = {};
  for (const [name, { value, paths }] of map) {
    if (!paths || paths.some(p => path.startsWith(p))) out[name] = value;
  }
  return out;
}

/**
 * Lesbare Fehlermeldung aus einer Fehlerantwort: detail (Text), FastAPI-422 mit
 * detail-Array ([{ loc, msg, type }] → erste msg), message; sonst „HTTP <status>“.
 */
export function errorMessage(data, status) {
  const d = data && typeof data === 'object' ? (data.detail ?? data.message) : null;
  if (typeof d === 'string' && d) return d;
  if (Array.isArray(d) && d.length) {
    const first = d[0];
    if (typeof first === 'string') return first;
    if (first && typeof first.msg === 'string') return first.msg;
  }
  if (d && typeof d === 'object' && typeof d.msg === 'string') return d.msg;
  return `HTTP ${status}`;
}

const params = new URLSearchParams(location.search);
export const DEMO = params.has('demo') && params.get('demo') !== '0';

const fixtureFiles = new Map();   // name -> Promise<object>
function fixturePath(url) { return url.split('?')[0]; }

/** Meldet eine Beispieldaten-Datei für den Demo-Modus an (ohne Wirkung ohne ?demo=1). */
export function registerFixtures(name) {
  if (!DEMO || fixtureFiles.has(name)) return;
  fixtureFiles.set(name, fetch(`/static/dev/fixtures/${name}.json`).then(r => (r.ok ? r.json() : {})).catch(() => ({})));
}

async function fromFixtures(url) {
  const key = fixturePath(url);
  for (const p of fixtureFiles.values()) {
    const data = await p;
    if (data && Object.prototype.hasOwnProperty.call(data, key)) return { hit: true, value: structuredClone(data[key]) };
  }
  return { hit: false };
}

async function request(method, url, body, { signal, timeout = 15000 } = {}) {
  if (DEMO && method === 'GET') {
    const f = await fromFixtures(url);
    if (f.hit) return f.value;
  }
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  if (signal) signal.addEventListener('abort', () => ctrl.abort(), { once: true });
  const headers = headersFor(url);
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  let res;
  try {
    res = await fetch(url, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
      credentials: 'same-origin',
    });
  } catch (e) {
    throw new ApiError(0, signal && signal.aborted ? 'Abgebrochen' : 'Server nicht erreichbar', url);
  } finally {
    clearTimeout(timer);
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const err = new ApiError(res.status, errorMessage(data, res.status), url, data);
    err.retryAfter = Number(res.headers.get('Retry-After')) || null;
    throw err;
  }
  return data;
}

export const api = {
  get: (url, opts) => request('GET', url, undefined, opts),
  post: (url, body = {}, opts) => request('POST', url, body, opts),
  put: (url, body = {}, opts) => request('PUT', url, body, opts),
  del: (url, opts) => request('DELETE', url, undefined, opts),
  /**
   * Standard-Header für folgende Anfragen setzen (value null/'' entfernt ihn).
   * opts.paths: nur an Pfade mit diesen Präfixen senden (sonst an alle).
   */
  setHeader(name, value, { paths = null } = {}) {
    if (value === null || value === undefined || value === '') defaultHeaders.delete(name);
    else defaultHeaders.set(name, { value: String(value), paths: paths && paths.length ? [...paths] : null });
  },
  getHeader: (name) => (defaultHeaders.has(name) ? defaultHeaders.get(name).value : null),
};

/**
 * Zentraler Poller.
 *   poller.setSources({ overview: '/api/v2/overview' })   // Quellen der aktiven Seite
 *   const off = poller.subscribe((data, meta) => ...)     // data = { overview: {...} }
 *   meta = { ts, errors: { key: ApiError }, ok: bool, demo: bool }
 * Fehler einzelner Quellen landen in meta.errors, die anderen Daten kommen trotzdem.
 */
class Poller {
  constructor() {
    this.interval = 5000;
    this.sources = {};
    this.subs = new Set();
    this.statusSubs = new Set();
    this.timer = null;
    this.running = false;
    this.inflight = null;
    this.last = { data: {}, meta: { ts: 0, errors: {}, ok: true, demo: DEMO } };
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) this._clear();
      else if (this.running) this.refresh();
    });
  }

  setInterval(ms) { this.interval = Math.max(1000, ms | 0); if (this.running) this._schedule(); }

  setSources(map) {
    this.sources = { ...(map || {}) };
    this.last = { data: {}, meta: { ts: 0, errors: {}, ok: true, demo: DEMO } };
    if (this.running) this.refresh();
  }

  subscribe(fn) { this.subs.add(fn); return () => this.subs.delete(fn); }
  /** Statusmeldungen für Banner/Statuszeile: fn(meta). */
  onStatus(fn) { this.statusSubs.add(fn); return () => this.statusSubs.delete(fn); }

  start() { this.running = true; this.refresh(); }
  stop() { this.running = false; this._clear(); if (this.inflight) this.inflight.abort(); }

  async refresh() {
    this._clear();
    if (this.inflight) this.inflight.abort();
    const ctrl = new AbortController();
    this.inflight = ctrl;
    const entries = Object.entries(this.sources);
    const data = {}; const errors = {};
    await Promise.all(entries.map(async ([key, url]) => {
      try { data[key] = await api.get(url, { signal: ctrl.signal }); } catch (e) { errors[key] = e; data[key] = null; }
    }));
    if (ctrl.signal.aborted) return;
    this.inflight = null;
    const failed = Object.values(errors);
    // „ok“ = Server erreichbar. 501 (noch nicht gebaut) zählt nicht als Ausfall.
    const ok = !failed.some(e => e.status === 0 || e.status >= 500 && !e.notImplemented);
    const meta = { ts: Date.now(), errors, ok, demo: DEMO };
    this.last = { data, meta };
    for (const fn of this.subs) { try { fn(data, meta); } catch (e) { console.error(e); } }
    for (const fn of this.statusSubs) { try { fn(meta); } catch (e) { console.error(e); } }
    if (this.running && !document.hidden) this._schedule();
  }

  _schedule() { this._clear(); this.timer = setTimeout(() => this.refresh(), this.interval); }
  _clear() { if (this.timer) { clearTimeout(this.timer); this.timer = null; } }
}

export const poller = new Poller();
