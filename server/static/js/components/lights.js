import { h, keepFocus } from '../core/dom.js';
import { levelLabel } from '../core/format.js';

/**
 * Gesundheits-Ampel je Bereich (Übersicht, Home-Health).
 * createLights({ items: [{ id, label, level, detail?, onClick? }], ariaLabel? })
 * → { el, update({ items }) }
 */
export function createLights(props = {}) {
  let p = { items: [], ariaLabel: 'Status je Bereich', ...props };
  const el = h('ul', { class: 'lights', role: 'list', style: { listStyle: 'none', margin: 0, padding: 0 } });
  let sig = null;
  function render() {
    el.setAttribute('aria-label', p.ariaLabel);
    // Nur neu zeichnen, wenn sich etwas geändert hat (sonst verliert ein fokussierter Knopf beim Poll den Fokus).
    const next = JSON.stringify([p.ariaLabel, p.items.map(it => [it.id, it.label, it.level, it.detail, !!it.onClick])]);
    if (next === sig) return;
    sig = next;
    keepFocus(el, () => el.replaceChildren(...p.items.map((it) => {
      const lvl = it.level || 'unknown';
      const inner = [
        h('span', { class: 'light__dot', 'aria-hidden': 'true' }),
        h('span', { class: 'light__label' }, it.label),
        h('span', { class: 'sr-only' }, `: ${levelLabel(lvl)}`),
        it.detail ? h('span', { class: 'light__detail' }, it.detail) : null,
      ];
      const content = it.onClick
        ? h('button', { type: 'button', class: `light light--${lvl}`, style: { width: '100%', border: 0, color: 'inherit', textAlign: 'left' }, onclick: it.onClick }, inner)
        : h('div', { class: `light light--${lvl}` }, inner);
      return h('li', { 'data-id': it.id }, content);
    })));
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
