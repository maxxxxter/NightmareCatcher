// Hülle der Oberfläche (B2): Navigation, Theme-Menü, Zeitraum, Poller, Seitenwechsel.
//
// Seitenvertrag (js/pages/<id>/index.js, default export):
//   {
//     title: 'Übersicht',
//     ranges?: true,                    // Zeitraumknöpfe in der Navigation zeigen
//     fixtures?: 'overview',            // Demo-Daten /static/dev/fixtures/<name>.json (nur mit ?demo=1)
//     sources?(ctx) → { key: url },     // was der zentrale Poller für die Seite holt
//     mount(el, ctx),                   // einmal beim Betreten
//     update(data, meta, ctx),          // nach jedem Poll: data = { key: antwort|null }, meta.errors = { key: ApiError }
//     route?(ctx),                      // Adresse innerhalb der Seite geändert (sonst neu mounten)
//     unmount(),                        // beim Verlassen: Timer/Listener/Diagramme aufräumen
//   }
//   ctx = { route: { page, params, query }, range, navigate, setQuery, api, refresh }
import { h, replace, keepFocus } from './core/dom.js';
import { api, poller, registerFixtures, DEMO } from './core/api.js';
import { parseHash, navigate, setQuery, onRoute } from './core/router.js';
import { THEMES, getChosenTheme, getServerTheme, setTheme, applyServerUi, applyTheme } from './core/theme.js';
import { loadCategories, fmtTime } from './core/format.js';
import { createRangeSelect } from './components/range.js';

export const PAGES = [
  { id: 'overview', label: 'Übersicht' },
  { id: 'incidents', label: 'Störungen' },
  { id: 'devices', label: 'Geräte' },
  { id: 'network', label: 'Netz' },
  { id: 'patterns', label: 'Muster' },
  { id: 'settings', label: 'Einstellungen' },
];
const DEFAULT_PAGE = 'overview';
const RANGE_KEY = 'nc-range';

const pageEl = document.getElementById('page');
const navPages = document.getElementById('nav-pages');
const banner = document.getElementById('banner');
const statusLeft = document.getElementById('status-left');
const statusRight = document.getElementById('status-right');

let current = null;   // { id, mod, ctx }
let offData = null;

// ---------- Navigation ----------
const links = PAGES.map(pg => h('a', { class: 'nav__link', href: `#/${pg.id}`, 'data-page': pg.id }, pg.label));
navPages.append(...links);

// Schmale Bildschirme: Die Seitenleiste scrollt waagerecht. Ein Verlaufsrand zeigt, dass
// links/rechts noch Links liegen; beim Routenwechsel rückt der aktive Link ins Bild.
function updateNavFade() {
  const max = navPages.scrollWidth - navPages.clientWidth;
  navPages.classList.toggle('has-more-left', max > 1 && navPages.scrollLeft > 1);
  navPages.classList.toggle('has-more-right', max > 1 && navPages.scrollLeft < max - 1);
}
function revealActiveLink() {
  const a = links.find(l => l.hasAttribute('aria-current'));
  if (a && navPages.scrollWidth > navPages.clientWidth) {
    const left = a.offsetLeft - navPages.offsetLeft;
    const right = left + a.offsetWidth;
    if (left < navPages.scrollLeft) navPages.scrollLeft = left - 16;
    else if (right > navPages.scrollLeft + navPages.clientWidth) navPages.scrollLeft = right - navPages.clientWidth + 16;
  }
  updateNavFade();
}
navPages.addEventListener('scroll', updateNavFade, { passive: true });
window.addEventListener('resize', updateNavFade);

function storedRange() { try { return localStorage.getItem(RANGE_KEY) || '24h'; } catch { return '24h'; } }
const rangeSel = createRangeSelect({
  value: storedRange(),
  onChange: (r) => { try { localStorage.setItem(RANGE_KEY, r); } catch { /* */ } setQuery({ range: r }); },
});
document.getElementById('nav-range').append(rangeSel.el);

// ---------- Menü (Theme, Galerie) ----------
const menuBtn = document.getElementById('menu-btn');
const menu = document.getElementById('menu');
function renderMenu() {
  const chosen = getChosenTheme();
  const server = THEMES.find(t => t.id === getServerTheme());
  const item = (label, checked, onclick) => h('button', { type: 'button', class: 'menu__item', role: 'menuitemradio', 'aria-checked': String(checked), tabindex: '-1', onclick }, label);
  keepFocus(menu, () => replace(menu,
    h('div', { class: 'menu__label' }, 'Darstellung'),
    item(server ? `Wie Einstellungen (${server.label})` : 'Wie System (hell/dunkel)', !chosen, () => { setTheme(null); renderMenu(); }),
    THEMES.map(t => item(t.label, chosen === t.id, () => { setTheme(t.id); renderMenu(); })),
    h('hr'),
    h('div', { class: 'menu__label' }, 'Entwicklung'),
    h('a', { class: 'menu__item', role: 'menuitem', href: '/static/dev/gallery.html', tabindex: '-1' }, 'Komponenten-Galerie'),
  ));
}
// Menü per Tastatur: Pfeil hoch/runter, Pos1/Ende; Tab schließt (Fokus geht weiter).
menu.addEventListener('keydown', (e) => {
  const items = [...menu.querySelectorAll('.menu__item')];
  if (!items.length) return;
  const i = items.indexOf(document.activeElement);
  let next = null;
  if (e.key === 'ArrowDown') next = items[(i + 1) % items.length];
  else if (e.key === 'ArrowUp') next = items[(i - 1 + items.length) % items.length];
  else if (e.key === 'Home') next = items[0];
  else if (e.key === 'End') next = items[items.length - 1];
  else if (e.key === 'Tab') { toggleMenu(false); menuBtn.focus(); return; }
  if (next) { e.preventDefault(); next.focus(); }
});
function toggleMenu(open = menu.hidden) {
  menu.hidden = !open;
  menuBtn.setAttribute('aria-expanded', String(open));
  if (open) { renderMenu(); const f = menu.querySelector('[aria-checked="true"]') || menu.querySelector('.menu__item'); if (f) f.focus(); }
}
menuBtn.addEventListener('click', (e) => { e.stopPropagation(); toggleMenu(); });
document.addEventListener('click', (e) => { if (!menu.hidden && !menu.contains(e.target)) toggleMenu(false); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !menu.hidden) { toggleMenu(false); menuBtn.focus(); } });

// ---------- Status, Banner ----------
poller.onStatus((meta) => {
  const errs = Object.values(meta.errors);
  const down = errs.find(e => e.status === 0);
  const auth = errs.find(e => e.unauthorized);
  // P11: Code aus der Antwort (session_required / server_module_off) hat einen eigenen, klaren Text.
  const access = errs.find(e => e.body && (e.body.code === 'session_required' || e.body.code === 'server_module_off'));
  if (down) showBanner('error', 'Server nicht erreichbar. Die Anzeige versucht es weiter.');
  else if (access) showBanner('warning', access.message);
  else if (auth) showBanner('warning', 'Für diese Ansicht ist eine Anmeldung nötig.');
  else if (errs.some(e => e.status >= 500 && !e.notImplemented)) showBanner('error', 'Der Server meldet einen Fehler. Einzelne Werte fehlen.');
  else hideBanner();
  statusLeft.textContent = down ? 'Keine Verbindung' : `Aktualisiert ${fmtTime(meta.ts, { seconds: true })}${meta.demo ? ' · Beispieldaten' : ''}`;
});
function showBanner(level, text) { banner.className = `banner banner--${level}`; banner.textContent = text; banner.hidden = false; }
function hideBanner() { banner.hidden = true; }

// Farbschema aus den Server-Einstellungen gilt, solange dieser Browser kein eigenes gewählt hat –
// und nur, wenn es dort ausdrücklich gesetzt ist; sonst Systemschema (hell/dunkel).
api.get('/api/v2/meta/ui').then(applyServerUi).catch(() => {});

api.get('/api/version').then((v) => {
  if (!v) return;
  statusRight.textContent = v.current ? `NightmareCatcher ${v.current}` : '';
  const b = document.getElementById('update-badge');
  if (v.update_available) { b.textContent = `Update ${v.latest}`; b.href = v.release_url || '#'; b.hidden = false; }
}).catch(() => {});

// ---------- Seitenwechsel ----------
function makeCtx(route) {
  const range = route.query.range || storedRange();
  return { route, range, navigate, setQuery, api, refresh: () => poller.refresh() };
}

let navSeq = 0;   // Navigationszähler: verwirft veraltete Seitenwechsel (Rennen bei schnellem Klicken)

function unmountCurrent() {
  if (offData) { try { offData(); } catch (e) { console.error(e); } offData = null; }
  if (current) { const old = current; current = null; try { old.mod.unmount && old.mod.unmount(); } catch (e) { console.error(e); } }
}

async function show(route) {
  const seq = ++navSeq;
  if (!PAGES.some(pg => pg.id === route.page)) { navigate(DEFAULT_PAGE, [], route.query, { replace: true }); return; }
  for (const a of links) { if (a.dataset.page === route.page) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); }
  revealActiveLink();
  const ctx = makeCtx(route);
  rangeSel.update({ value: ctx.range });

  if (current && current.id === route.page && current.mod.route) {
    current.ctx = ctx;
    current.mod.route(ctx);
    poller.setSources(current.mod.sources ? current.mod.sources(ctx) : {});
    return;
  }
  const rangeChangedOnly = current && current.id === route.page && current.ctx.range !== ctx.range
    && JSON.stringify(current.ctx.route.params) === JSON.stringify(route.params);
  if (rangeChangedOnly) {
    current.ctx = ctx;
    poller.setSources(current.mod.sources ? current.mod.sources(ctx) : {});
    return;
  }
  unmountCurrent();
  poller.setSources({});
  pageEl.replaceChildren();

  let mod;
  try { mod = (await import(`./pages/${route.page}/index.js`)).default; } catch (e) {
    if (seq !== navSeq) return;
    console.error(e); showBanner('error', 'Seite konnte nicht geladen werden.'); return;
  }
  // Inzwischen wurde weiter navigiert: diese Seite nicht mehr aufbauen.
  if (seq !== navSeq) return;
  unmountCurrent();
  current = { id: route.page, mod, ctx };
  document.title = `${mod.title || route.page} · NightmareCatcher`;
  document.getElementById('nav-range').hidden = !mod.ranges;
  if (mod.fixtures) registerFixtures(mod.fixtures);
  pageEl.replaceChildren();
  try { mod.mount(pageEl, ctx); } catch (e) { console.error(e); showBanner('error', 'Fehler beim Aufbau der Seite.'); }
  offData = poller.subscribe((data, meta) => {
    if (!current || current.mod !== mod) return;
    try { mod.update && mod.update(data, meta, current.ctx); } catch (e) { console.error(e); }
  });
  poller.setSources(mod.sources ? mod.sources(ctx) : {});
}

applyTheme();
loadCategories((u) => api.get(u)).finally(() => {
  onRoute(show);
  show(parseHash());
  poller.start();
});
if (DEMO) document.documentElement.dataset.demo = '1';
