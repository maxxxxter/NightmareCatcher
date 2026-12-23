import { h } from '../core/dom.js';
import { fmtNumber } from '../core/format.js';

/**
 * Heatmap (z. B. Wochentag × Stunde). DOM-Raster, Farbe per color-mix aus einem Token.
 * createHeatmap({
 *   rows: ['Mo', …], cols: ['0', …, '23'],
 *   values: number[][] (rows × cols, null = keine Daten),
 *   max?: auto, color?: 'error' (Token-Name), format?: (v) => string,
 *   colLabelEvery?: 3, unit?: 'Ereignisse', ariaLabel?, legend?: true
 * }) → { el, update(patch) }
 */
export function createHeatmap(props = {}) {
  let p = { rows: [], cols: [], values: [], color: 'error', colLabelEvery: 3, legend: true, unit: '', ...props };
  const grid = h('div', { class: 'heatmap', role: 'table' });
  const scale = h('div', { class: 'heatmap__scale', 'aria-hidden': 'true' });
  const el = h('div', null, grid, scale);

  function render() {
    const fmt = p.format || (v => `${fmtNumber(v, v % 1 ? 1 : 0)}${p.unit ? ` ${p.unit}` : ''}`);
    const flat = p.values.flat().filter(v => v != null && isFinite(v));
    const max = p.max ?? Math.max(1, ...flat);
    const token = `var(--c-${p.color})`;
    grid.style.gridTemplateColumns = `auto repeat(${p.cols.length}, minmax(12px, 1fr))`;
    grid.setAttribute('aria-label', p.ariaLabel || 'Heatmap');
    const header = h('div', { role: 'row', style: { display: 'contents' } },
      h('span', { role: 'columnheader' }),
      ...p.cols.map((c, i) => h('span', { class: 'heatmap__collabel', role: 'columnheader', 'aria-label': String(c) }, i % p.colLabelEvery === 0 ? String(c) : '')));
    const rows = p.rows.map((r, ri) => h('div', { role: 'row', style: { display: 'contents' } },
      h('span', { class: 'heatmap__rowlabel', role: 'rowheader' }, r),
      ...p.cols.map((c, ci) => {
        const v = p.values[ri] ? p.values[ri][ci] : null;
        const has = v != null && isFinite(v);
        const pct = has ? Math.round(12 + 88 * Math.min(1, v / max)) : 0;
        const label = `${r}, ${c}: ${has ? fmt(v) : 'keine Daten'}`;
        return h('span', {
          class: 'heatmap__cell', role: 'cell', title: label, 'aria-label': label,
          style: has && v > 0 ? { background: `color-mix(in srgb, ${token} ${pct}%, var(--c-graph-bg))` } : null,
        });
      })));
    grid.replaceChildren(header, ...rows);
    scale.hidden = !p.legend;
    scale.replaceChildren(h('span', null, fmt(0)),
      h('span', { class: 'heatmap__scale-bar', style: { background: `linear-gradient(90deg, var(--c-graph-bg), ${token})` } }),
      h('span', null, fmt(max)));
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
