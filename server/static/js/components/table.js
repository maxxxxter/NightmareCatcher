import { h, append, keepFocus, makeActivatable } from '../core/dom.js';
import { DASH } from '../core/format.js';

/**
 * Tabelle mit Scroll-Container, fester Kopfzeile und Sortierung.
 * createTable({
 *   columns: [{ key, label, align?: 'right', format?: (wert, zeile) => string|Node,
 *               sortable?: true, sortValue?: (zeile) => any, width? }],
 *   rows: object[], rowKey?: 'id', onRowClick?: (zeile) => void, rowRole?: 'link'|'button',
 *   sort?: { key, dir: 'asc'|'desc' }, maxHeight?: 360, empty?: 'Keine Einträge', caption?
 * }) → { el, update(patch) }
 * Zeilen mit onRowClick sind per Tastatur erreichbar (Tab, Enter oder Leertaste) und tragen
 * role="link" (Standard, führt woandershin) bzw. rowRole: 'button' (schaltet etwas auf der Seite).
 */
export function createTable(props = {}) {
  let p = { rows: [], columns: [], empty: 'Keine Einträge', maxHeight: 360, rowKey: 'id', ...props };
  let sort = p.sort || null;
  const table = h('table', { class: 'table' });
  const el = h('div', { class: 'table-wrap' }, table);

  function sortedRows() {
    if (!sort) return p.rows;
    const col = p.columns.find(c => c.key === sort.key);
    if (!col) return p.rows;
    const get = col.sortValue || (r => r[col.key]);
    const dir = sort.dir === 'desc' ? -1 : 1;
    return [...p.rows].sort((a, b) => {
      const x = get(a), y = get(b);
      if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
      return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), 'de', { numeric: true })) * dir;
    });
  }

  function render() { keepFocus(table, draw); }
  function draw() {
    el.style.maxHeight = p.maxHeight ? `${p.maxHeight}px` : '';
    const thead = h('thead', null, h('tr', null, ...p.columns.map((c) => {
      const isNum = c.align === 'right';
      const th = h('th', { scope: 'col', 'data-focus-key': `th:${c.key}`, class: isNum ? 'is-num' : null, style: c.width ? { width: c.width } : null });
      if (c.sortable === false) th.textContent = c.label;
      else {
        th.setAttribute('aria-sort', sort && sort.key === c.key ? (sort.dir === 'desc' ? 'descending' : 'ascending') : 'none');
        th.append(h('button', { type: 'button', onclick: () => {
          sort = sort && sort.key === c.key ? { key: c.key, dir: sort.dir === 'asc' ? 'desc' : 'asc' } : { key: c.key, dir: 'asc' };
          render();
        } }, c.label));
      }
      return th;
    })));
    const rows = sortedRows();
    const tbody = h('tbody');
    if (!rows.length) {
      tbody.append(h('tr', null, h('td', { colspan: p.columns.length, class: 'muted', style: { textAlign: 'center', padding: '18px' } }, p.empty)));
    }
    for (const r of rows) {
      const tr = h('tr', { 'data-key': r[p.rowKey] ?? null });
      if (p.onRowClick) makeActivatable(tr, () => p.onRowClick(r), { role: p.rowRole || 'link' });
      for (const c of p.columns) {
        const v = r[c.key];
        const out = c.format ? c.format(v, r) : (v == null || v === '' ? DASH : v);
        tr.append(append(h('td', { class: c.align === 'right' ? 'is-num' : null }), [out]));
      }
      tbody.append(tr);
    }
    table.replaceChildren(p.caption ? h('caption', { class: 'sr-only' }, p.caption) : '', thead, tbody);
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; if (patch.sort) sort = patch.sort; render(); } };
}
