import { h, svg, replace } from '../core/dom.js';

const ICONS = {
  ok: 'M5 12l4 4 10-10',
  empty: 'M4 7h16M4 12h10M4 17h7',
  error: 'M12 7v6M12 17v.5M3 20L12 4l9 16z',
  soon: 'M12 7v5l3 3M12 21a9 9 0 1 1 0-18 9 9 0 0 1 0 18z',
  offline: 'M3 3l18 18M8.5 16.5a5 5 0 0 1 7 0M5 12.5a10 10 0 0 1 4-2.4M19 12.5a10 10 0 0 0-2.3-1.6M2 8.8a15 15 0 0 1 6-3.3M22 8.8A15 15 0 0 0 12 5',
};

/**
 * Leerzustand / Platzhalter.
 * createEmpty({ title, text?, icon?: 'ok'|'empty'|'error'|'soon'|'offline', action?: { label, onClick }, compact? })
 * → { el, update(patch) }
 */
export function createEmpty(props = {}) {
  let p = { icon: 'empty', ...props };
  const el = h('div', { class: 'empty', role: 'status' });
  function render() {
    el.className = `empty${p.compact ? ' empty--compact' : ''}`;
    replace(el,
      svg('svg', { class: 'empty__icon', viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' },
        svg('path', { d: ICONS[p.icon] || ICONS.empty })),
      p.title ? h('div', { class: 'empty__title' }, p.title) : null,
      p.text ? h('div', null, p.text) : null,
      p.action ? h('button', { type: 'button', class: 'btn', onclick: p.action.onClick }, p.action.label) : null,
    );
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
