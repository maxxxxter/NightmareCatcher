import { h } from '../core/dom.js';
import { levelLabel } from '../core/format.js';

/**
 * Gesundheits-Ampel je Bereich (Übersicht, Home-Health).
 * createLights({ items: [{ id, label, level, detail?, onClick? }], ariaLabel? })
 * → { el, update({ items }) }
 */
export function createLights(props = {}) {
  let p = { items: [], ariaLabel: 'Status je Bereich', ...props };
  const el = h('ul', { class: 'lights', role: 'list', style: { listStyle: 'none', margin: 0, padding: 0 } });
  function render() {
    el.setAttribute('aria-label', p.ariaLabel);
    el.replaceChildren(...p.items.map((it) => {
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
    }));
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
