// Theme-Wahl (B2): unifi (Standard), hell, radler.
//
// Reihenfolge, welches Theme gilt:
//   1. Vorschau (previewTheme, z. B. in den Einstellungen vor dem Speichern, nicht gespeichert)
//   2. eigene Wahl dieses Browsers (Menü oben links, localStorage „nc-theme“)
//   3. Server-Einstellung „theme“, aber nur wenn dort ausdrücklich gesetzt (GET /api/v2/meta/ui,
//      explicit: true; zwischengespeichert in „nc-theme-server“, damit index.html sie schon vor
//      dem ersten Zeichnen setzen kann)
//   4. ohne alles: Systemschema hell → „hell“ (per CSS), sonst „unifi“
// Das aktive Theme steht als data-theme auf <html>. Änderungen lösen das Ereignis
// 'nc-theme' auf window aus (Diagramme zeichnen neu).

export const THEMES = [
  { id: 'unifi', label: 'UniFi' },
  { id: 'hell', label: 'Hell' },
  { id: 'radler', label: 'Radler Labs' },
];
const KEY = 'nc-theme';
const SERVER_KEY = 'nc-theme-server';
const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
let preview = null;

const valid = (t) => THEMES.some(x => x.id === t);
function read(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}
function write(key, value) {
  try { if (value) localStorage.setItem(key, value); else localStorage.removeItem(key); } catch { /* privater Modus */ }
}

/** Eigene Wahl dieses Browsers oder null (= Server-Einstellung). */
export function getChosenTheme() {
  const t = read(KEY);
  return valid(t) ? t : null;
}

/** Theme aus den Server-Einstellungen (zuletzt bekannt) oder null. */
export function getServerTheme() {
  const t = read(SERVER_KEY);
  return valid(t) ? t : null;
}

function effectiveAttr() {
  return preview || getChosenTheme() || getServerTheme();
}

/** Tatsächlich aktives Theme. */
export function getTheme() {
  return effectiveAttr() || (media && media.matches ? 'hell' : 'unifi');
}

/** Eigene Wahl dieses Browsers: 'unifi' | 'hell' | 'radler' | null (= Server-Einstellung folgen). */
export function setTheme(id) {
  write(KEY, valid(id) ? id : null);
  applyTheme();
}

/** Server-Einstellung übernehmen (Standard für Browser ohne eigene Wahl). */
export function setServerTheme(id) {
  const next = valid(id) ? id : null;
  if (next === getServerTheme()) return;
  write(SERVER_KEY, next);
  applyTheme();
}

/**
 * Antwort von GET /api/v2/meta/ui übernehmen: Die Server-Vorgabe gilt nur, wenn sie dort
 * ausdrücklich gesetzt ist (explicit). Sonst folgt die Oberfläche dem Systemschema.
 * Ältere Server ohne „explicit“ gelten als ausdrücklich (bisheriges Verhalten).
 */
export function applyServerUi(ui) {
  if (!ui || !ui.theme) return;
  setServerTheme(ui.explicit === false ? null : ui.theme);
}

/** Vorschau ohne zu speichern; null beendet die Vorschau. */
export function previewTheme(id) {
  const next = valid(id) ? id : null;
  if (next === preview) return;
  preview = next;
  applyTheme();
}

export function applyTheme() {
  const t = effectiveAttr();
  if (t) document.documentElement.setAttribute('data-theme', t);
  else document.documentElement.removeAttribute('data-theme');
  window.dispatchEvent(new CustomEvent('nc-theme', { detail: { theme: getTheme() } }));
}

/** Liefert eine Funktion zum Abmelden. */
export function onThemeChange(fn) {
  const h = () => fn(getTheme());
  window.addEventListener('nc-theme', h);
  return () => window.removeEventListener('nc-theme', h);
}

if (media) {
  const h = () => { if (!effectiveAttr()) applyTheme(); };
  if (media.addEventListener) media.addEventListener('change', h); else media.addListener(h);
}
