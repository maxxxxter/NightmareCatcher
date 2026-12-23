import { h } from '../core/dom.js';
import { RANGE_LABELS } from '../core/format.js';

/**
 * Zeitraumknöpfe (flache Textknöpfe, 9 pt): 5m, 1h, 24h, 7d, 30d.
 * createRangeSelect({ value: '24h', ranges?: string[], onChange(range), label? })
 * → { el, update({ value }) }
 */
export function createRangeSelect(props = {}) {
  let p = { value: '24h', ranges: ['5m', '1h', '24h', '7d', '30d'], label: 'Zeitraum', ...props };
  const el = h('div', { class: 'range', role: 'group', 'aria-label': p.label });
  const buttons = p.ranges.map(r => h('button', {
    type: 'button', class: 'range__btn', 'data-range': r, title: RANGE_LABELS[r] || r,
    onclick: () => { if (r !== p.value) { p.value = r; render(); p.onChange && p.onChange(r); } },
  }, r));
  el.append(...buttons);
  function render() { for (const b of buttons) b.setAttribute('aria-pressed', String(b.dataset.range === p.value)); }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
