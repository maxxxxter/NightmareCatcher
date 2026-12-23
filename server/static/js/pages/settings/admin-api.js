// Admin-Zugriff für die Einstellungen-Seite (P8).
//
// Die Admin-Endpunkte (/api/v2/admin/*) verlangen von anderen Geräten den Header
// X-Admin-Password (URL-kodiert, siehe docs/api-v2.md Abschnitt 2). core/api.js
// kennt keine eigenen Header; deshalb setzt dieses Modul den Header selbst und
// nutzt sonst dasselbe Fehlerformat (ApiError).
// Änderungswunsch Basis: api.js um Standard-Header ergänzen (api.setHeader).
import { ApiError, DEMO } from '../../core/api.js';

const PW_KEY = 'nc-admin-pw';

export function getPassword() {
  try { return sessionStorage.getItem(PW_KEY) || ''; } catch { return ''; }
}
export function setPassword(pw) {
  try { if (pw) sessionStorage.setItem(PW_KEY, pw); else sessionStorage.removeItem(PW_KEY); } catch { /* privat */ }
}

let fixtures = null;
async function fromFixtures(url) {
  if (!DEMO) return { hit: false };
  if (!fixtures) fixtures = fetch('/static/dev/fixtures/settings.json').then(r => (r.ok ? r.json() : {})).catch(() => ({}));
  const data = await fixtures;
  const key = url.split('?')[0];
  return data && Object.prototype.hasOwnProperty.call(data, key) ? { hit: true, value: structuredClone(data[key]) } : { hit: false };
}

async function request(method, url, body, { timeout = 20000 } = {}) {
  if (method === 'GET') {
    const f = await fromFixtures(url);
    if (f.hit) return f.value;
  } else if (DEMO) {
    // Im Demo-Modus wird nichts gespeichert.
    return method === 'PUT' && url.endsWith('/settings') ? { ...(body || {}), _demo: true } : { success: true, message: 'Demo-Modus: nichts gespeichert.' };
  }
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const pw = getPassword();
  if (pw) headers['X-Admin-Password'] = encodeURIComponent(pw);
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  let res;
  try {
    res = await fetch(url, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined, signal: ctrl.signal, credentials: 'same-origin' });
  } catch {
    throw new ApiError(0, 'Server nicht erreichbar', url);
  } finally {
    clearTimeout(timer);
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const msg = (data && (data.detail || data.message)) || `HTTP ${res.status}`;
    const err = new ApiError(res.status, typeof msg === 'string' ? msg : `HTTP ${res.status}`, url, data);
    err.retryAfter = Number(res.headers.get('Retry-After')) || null;
    throw err;
  }
  return data;
}

export const admin = {
  get: (url) => request('GET', url),
  put: (url, body = {}) => request('PUT', url, body),
  post: (url, body = {}) => request('POST', url, body, { timeout: 45000 }),
};
