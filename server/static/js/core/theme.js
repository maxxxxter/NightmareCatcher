// Theme-Wahl (B2): unifi (Standard), hell, radler.
// Gewähltes Theme steht in localStorage und als data-theme auf <html>.
// Ohne Wahl: Systemschema hell → „hell“ (per CSS), sonst „unifi“.
// Änderungen lösen das Ereignis 'nc-theme' auf window aus (Diagramme zeichnen neu).

export const THEMES = [
  { id: 'unifi', label: 'UniFi' },
  { id: 'hell', label: 'Hell' },
  { id: 'radler', label: 'Radler Labs' },
];
const KEY = 'nc-theme';
const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;

function stored() {
  try { return localStorage.getItem(KEY); } catch { return null; }
}

/** Gewähltes Theme oder null (= automatisch). */
export function getChosenTheme() {
  const t = stored();
  return THEMES.some(x => x.id === t) ? t : null;
}

/** Tatsächlich aktives Theme. */
export function getTheme() {
  return getChosenTheme() || (media && media.matches ? 'hell' : 'unifi');
}

/** id: 'unifi' | 'hell' | 'radler' | null (automatisch). */
export function setTheme(id) {
  try {
    if (id && THEMES.some(x => x.id === id)) localStorage.setItem(KEY, id);
    else localStorage.removeItem(KEY);
  } catch { /* privater Modus */ }
  applyTheme();
}

export function applyTheme() {
  const t = getChosenTheme();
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
  const h = () => { if (!getChosenTheme()) applyTheme(); };
  if (media.addEventListener) media.addEventListener('change', h); else media.addListener(h);
}
