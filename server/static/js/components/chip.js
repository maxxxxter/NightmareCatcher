import { h } from '../core/dom.js';
import { levelLabel } from '../core/format.js';

/**
 * Status-Chip.
 * createChip({ level: 'ok'|'warning'|'error'|'info'|'unknown', label?, title?, plain? })
 * → { el, update(patch) }. Ohne label wird die Standardbeschriftung der Stufe genutzt.
 * Die Farbe steckt im Punkt und Hintergrund, der Text bleibt in Textfarbe (Kontrast).
 */
export function createChip(props = {}) {
  let p = { level: 'unknown', ...props };
  const el = h('span', { class: 'chip' });
  function render() {
    el.className = `chip chip--${p.level || 'unknown'}${p.plain ? ' chip--plain' : ''}`;
    el.textContent = p.label ?? levelLabel(p.level);
    if (p.title) el.title = p.title; else el.removeAttribute('title');
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
