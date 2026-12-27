// Ausbaustufe und Funktionsumfang für die Oberfläche (P15, Vertrag: docs/api-v2.md 5.9).
//
// Eine Quelle für alle Seiten: GET /api/v2/meta/capabilities (auch ohne Sitzung
// erreichbar). Geladen beim Start, danach alle 30 s und sofort nach refreshCapabilities()
// (z. B. nach dem Speichern des Server-Modul-Schalters oder im Assistenten).
//
//   import { getCapabilities, onCapabilities, refreshCapabilities, featureStatus } from './capabilities.js';
//   const off = onCapabilities((caps) => …);   // sofort mit dem letzten Stand, wenn vorhanden
//
// Seiten zeigen bei status "limited" einen Hinweis („Volle Funktion mit Server-Modul“)
// und bei "unavailable" eine Erklärung statt eines gesperrten Knopfs.
import { api } from './api.js';

const REFRESH_MS = 30000;
let caps = null;
let timer = null;
let inflight = null;
const listeners = new Set();

export function getCapabilities() { return caps; }

/** Status einer Funktion: "full" | "limited" | "unavailable" | null (unbekannt). */
export function featureStatus(id, c = caps) {
  return (c && c.features && c.features[id] && c.features[id].status) || null;
}

export function onCapabilities(fn) {
  listeners.add(fn);
  if (caps) { try { fn(caps); } catch (e) { console.error(e); } }
  return () => listeners.delete(fn);
}

function publish(next) {
  caps = next;
  for (const fn of [...listeners]) { try { fn(caps); } catch (e) { console.error(e); } }
}

export function refreshCapabilities() {
  if (inflight) return inflight;
  inflight = api.get('/api/v2/meta/capabilities')
    .then((c) => { if (c && c.features) publish(c); return caps; })
    .catch(() => caps)
    .finally(() => { inflight = null; });
  return inflight;
}

/** Start: einmal laden, danach regelmäßig (pausiert, solange der Tab versteckt ist). */
export function startCapabilities() {
  if (timer) return refreshCapabilities();
  timer = setInterval(() => { if (!document.hidden) refreshCapabilities(); }, REFRESH_MS);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshCapabilities(); });
  return refreshCapabilities();
}

/** Für Tests/Galerie: Stand direkt setzen. */
export function setCapabilitiesForTest(c) { publish(c); }
