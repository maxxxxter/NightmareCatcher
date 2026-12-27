// Admin-Zugriff für die Einstellungen-Seite (P8).
//
// Die Admin-Endpunkte (/api/v2/admin/*) verlangen von anderen Geräten den Header
// X-Admin-Password (URL-kodiert, siehe docs/api-v2.md Abschnitt 2). Das Passwort
// liegt für die Sitzung in sessionStorage und wird über api.setHeader() nur an die
// geschützten Pfade gehängt (ADMIN_PATHS), nicht an die Polls der übrigen Seiten.
// Fehler kommen als ApiError aus core/api.js.
import { api, DEMO } from '../../core/api.js';

const PW_KEY = 'nc-admin-pw';
const HEADER = 'X-Admin-Password';
/** Pfade, die das Admin-Passwort brauchen (docs/api-v2.md: Schutz „Admin“). */
export const ADMIN_PATHS = ['/api/v2/admin/', '/api/v2/notify/', '/api/v2/bridge/test', '/api/v2/role/'];

export function getPassword() {
  try { return sessionStorage.getItem(PW_KEY) || ''; } catch { return ''; }
}
export function setPassword(pw) {
  try { if (pw) sessionStorage.setItem(PW_KEY, pw); else sessionStorage.removeItem(PW_KEY); } catch { /* privat */ }
  api.setHeader(HEADER, pw ? encodeURIComponent(pw) : null, { paths: ADMIN_PATHS });
}
// Passwort aus einer früheren Anfrage dieser Sitzung übernehmen.
setPassword(getPassword());

let fixtures = null;
async function fromFixtures(url) {
  if (!DEMO) return { hit: false };
  if (!fixtures) fixtures = fetch('/static/dev/fixtures/settings.json').then(r => (r.ok ? r.json() : {})).catch(() => ({}));
  const data = await fixtures;
  const key = url.split('?')[0];
  return data && Object.prototype.hasOwnProperty.call(data, key) ? { hit: true, value: structuredClone(data[key]) } : { hit: false };
}

async function get(url) {
  const f = await fromFixtures(url);
  return f.hit ? f.value : api.get(url, { timeout: 20000 });
}

function demoWrite(method, url, body) {
  // Im Demo-Modus wird nichts gespeichert.
  return method === 'PUT' && url.endsWith('/settings') ? { ...(body || {}), _demo: true } : { success: true, message: 'Demo-Modus: nichts gespeichert.' };
}

export const admin = {
  get,
  put: async (url, body = {}) => (DEMO ? demoWrite('PUT', url, body) : api.put(url, body, { timeout: 20000 })),
  post: async (url, body = {}) => (DEMO ? demoWrite('POST', url, body) : api.post(url, body, { timeout: 45000 })),
  del: async (url) => (DEMO ? demoWrite('DELETE', url) : api.del(url, { timeout: 20000 })),
};
