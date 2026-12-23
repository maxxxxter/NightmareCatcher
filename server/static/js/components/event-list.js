import { h, keepFocus } from '../core/dom.js';
import { fmtDateTime, fmtRelative, categoryLabel, severityLevel, severityLabel, sourceLabel } from '../core/format.js';
import { createChip } from './chip.js';
import { createEmpty } from './empty.js';

/**
 * Ereignisliste.
 * createEventList({
 *   events: [{ id, ts, severity: 'critical'|'warning'|'info', category, device_name?, floor?, source?, message? }],
 *   limit?: 100, maxHeight?: 420, onClick?: (ereignis) => void,
 *   empty?: { title, text }   // Leerzustand
 * }) → { el, update(patch) }
 */
export function createEventList(props = {}) {
  let p = { events: [], limit: 100, maxHeight: 420, empty: { title: 'Keine Ereignisse', text: 'Im gewählten Zeitraum ist nichts passiert.', icon: 'ok' }, ...props };
  const list = h('ul', { class: 'events', 'aria-label': 'Ereignisse' });
  const el = h('div', null, list);

  function render() { keepFocus(list, draw); }
  function draw() {
    list.style.maxHeight = p.maxHeight ? `${p.maxHeight}px` : '';
    const events = (p.events || []).slice(0, p.limit);
    if (!events.length) { list.replaceChildren(h('li', null, createEmpty({ ...p.empty, compact: true }).el)); return; }
    list.replaceChildren(...events.map((e) => {
      const lvl = severityLevel(e.severity);
      const title = [categoryLabel(e.category), e.device_name].filter(Boolean).join(' · ');
      const meta = [e.floor, e.source ? sourceLabel(e.source) : null, fmtRelative(e.ts)].filter(Boolean).join(' · ');
      const li = h('li', { class: 'event', 'data-id': e.id ?? null },
        h('time', { class: 'event__time', datetime: new Date((e.ts >= 1e12 ? e.ts : e.ts * 1000)).toISOString() }, fmtDateTime(e.ts)),
        createChip({ level: lvl, label: severityLabel(e.severity) }).el,
        h('div', { class: 'event__main' },
          h('div', { class: 'event__title' }, title),
          e.message ? h('div', { class: 'event__msg' }, e.message) : null,
          h('div', { class: 'event__meta' }, meta)));
      if (p.onClick) {
        li.classList.add('is-clickable'); li.tabIndex = 0;
        li.addEventListener('click', () => p.onClick(e));
        li.addEventListener('keydown', (k) => { if (k.key === 'Enter') p.onClick(e); });
      }
      return li;
    }));
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
