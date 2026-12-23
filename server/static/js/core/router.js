// Hash-Routing (B2). Adressen: #/<seite>[/<teil>...][?schluessel=wert]
// Beispiele: #/overview, #/devices/aa:bb:cc:dd:ee:ff?range=24h, #/incidents/42

export function parseHash(hash = location.hash) {
  const raw = hash.replace(/^#\/?/, '');
  const [path, qs = ''] = raw.split('?');
  const parts = path.split('/').filter(Boolean).map(decodeURIComponent);
  const query = Object.fromEntries(new URLSearchParams(qs));
  return { page: parts[0] || '', params: parts.slice(1), query };
}

// ':' ist im Fragment erlaubt und bleibt lesbar (MAC-Adressen); parseHash dekodiert beides gleich.
const encodePart = (p) => encodeURIComponent(String(p)).replace(/%3A/gi, ':');

export function buildHash(page, params = [], query = {}) {
  const path = [page, ...params].map(encodePart).join('/');
  const q = new URLSearchParams(Object.entries(query).filter(([, v]) => v != null && v !== '')).toString();
  return `#/${path}${q ? `?${q}` : ''}`;
}

/** Navigiert; replace=true ersetzt den Verlaufseintrag (z. B. beim Zeitraumwechsel). */
export function navigate(page, params = [], query = {}, { replace = false } = {}) {
  const h = buildHash(page, params, query);
  if (replace) { history.replaceState(null, '', h); window.dispatchEvent(new HashChangeEvent('hashchange')); }
  else location.hash = h;
}

/** Ändert nur Query-Werte der aktuellen Adresse. */
export function setQuery(patch, opts = { replace: true }) {
  const r = parseHash();
  navigate(r.page, r.params, { ...r.query, ...patch }, opts);
}

export function onRoute(fn) {
  const h = () => fn(parseHash());
  window.addEventListener('hashchange', h);
  return () => window.removeEventListener('hashchange', h);
}
