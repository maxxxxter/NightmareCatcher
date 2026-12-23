// Kleine DOM-Helfer (B2). Text wird immer als Textknoten gesetzt, nie als HTML:
// Gerätenamen und Log-Texte aus dem Netz können so kein Script einschleusen.

/**
 * h('div', { class: 'card', onclick: fn, 'aria-label': 'x' }, 'Text', kindElement)
 * - Attribute mit Wert null/undefined/false werden weggelassen, true setzt ein leeres Attribut.
 * - on<Ereignis> registriert einen Listener. `dataset` und `style` dürfen Objekte sein.
 * - Kinder: Strings/Zahlen (als Text), Nodes, Arrays, null/false (ignoriert).
 */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k === 'dataset') Object.assign(el.dataset, v);
      else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else if (k === 'class' || k === 'className') el.className = Array.isArray(v) ? v.filter(Boolean).join(' ') : v;
      else el.setAttribute(k, v === true ? '' : String(v));
    }
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const c of [children].flat(Infinity)) {
    if (c == null || c === false || c === true) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

/** Ersetzt alle Kinder von el. */
export function replace(el, ...children) {
  el.replaceChildren();
  return append(el, children);
}

/** SVG-Element erzeugen (für Icons). */
export function svg(tag, attrs = {}, ...children) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) el.setAttribute(k, String(v));
  for (const c of children.flat()) if (c) el.append(c);
  return el;
}

let _uid = 0;
/** Eindeutige ID für aria-labelledby & Co. */
export function uid(prefix = 'nc') { _uid += 1; return `${prefix}-${_uid}`; }

/** Liest eine CSS-Variable (z. B. '--c-ok') am Wurzelelement. */
export function cssVar(name, el = document.documentElement) {
  return getComputedStyle(el).getPropertyValue(name).trim();
}

/**
 * Macht ein Nicht-Knopf-Element (li, tr) bedienbar wie einen Link/Knopf: role, tabindex,
 * Klick, Enter und Leertaste (nur wenn das Element selbst den Fokus hat, nicht ein Knopf darin).
 */
export function makeActivatable(el, onActivate, { role = 'link', label } = {}) {
  el.classList.add('is-clickable');
  el.tabIndex = 0;
  el.setAttribute('role', role);
  if (label) el.setAttribute('aria-label', label);
  el.addEventListener('click', (e) => onActivate(e));
  el.addEventListener('keydown', (e) => {
    if (e.target !== el) return;
    if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') { e.preventDefault(); onActivate(e); }
  });
  return el;
}

const FOCUSABLE = 'a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])';
const FOCUS_KEYS = ['data-focus-key', 'data-key', 'data-id'];

/**
 * Führt fn() aus (z. B. Neuaufbau einer Liste) und stellt danach den Tastaturfokus
 * wieder her, wenn er vorher in root lag. Wiedererkannt wird das Element über das
 * nächste Elternelement mit data-focus-key/data-key/data-id (und die Position darin),
 * sonst über die Position unter allen fokussierbaren Elementen von root.
 * So springt der Fokus beim 5-s-Poll nicht mehr auf <body>.
 */
export function keepFocus(root, fn) {
  const a = document.activeElement;
  if (!root || !a || a === document.body || !root.contains(a) || a === root) return fn();
  let mark = null;
  const holder = a.closest(FOCUS_KEYS.map(k => `[${k}]`).join(','));
  if (holder && root.contains(holder) && holder !== root) {
    const attr = FOCUS_KEYS.find(k => holder.hasAttribute(k));
    const inner = holder === a ? -1 : [...holder.querySelectorAll(FOCUSABLE)].indexOf(a);
    mark = { attr, value: holder.getAttribute(attr), inner };
  } else {
    mark = { index: [...root.querySelectorAll(FOCUSABLE)].indexOf(a) };
  }
  const out = fn();
  if (document.activeElement && document.activeElement !== document.body && root.contains(document.activeElement)) return out;
  let target = null;
  if (mark.attr) {
    const esc = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(mark.value) : String(mark.value).replace(/["\\]/g, '\\$&');
    const nh = root.querySelector(`[${mark.attr}="${esc}"]`);
    if (nh) target = mark.inner < 0 ? nh : nh.querySelectorAll(FOCUSABLE)[mark.inner] || nh;
  } else if (mark.index >= 0) {
    target = root.querySelectorAll(FOCUSABLE)[mark.index] || null;
  }
  if (target && typeof target.focus === 'function') target.focus({ preventScroll: true });
  return out;
}
