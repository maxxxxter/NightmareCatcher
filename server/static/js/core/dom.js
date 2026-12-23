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
