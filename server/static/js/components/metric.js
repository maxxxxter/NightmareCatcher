import { h } from '../core/dom.js';
import { fmtNumber, percentLevel, DASH } from '../core/format.js';

/**
 * Große Kennzahl mit optionalem 5-px-Balken (ab 70 % warning, ab 90 % error).
 * createMetric({
 *   label, value: number|string|null, unit?, digits?: 0,
 *   percent?: 0..100 (Balken; ohne Wert kein Balken),
 *   level?: 'ok'|'warning'|'error'  (überschreibt die Stufe aus percent),
 *   colorValue?: bool (Zahl in Stufenfarbe, Standard: nur bei warning/error),
 *   hint?, size?: 'lg'|'sm'
 * }) → { el, update(patch) }
 */
export function createMetric(props = {}) {
  let p = { digits: 0, size: 'lg', ...props };
  const label = h('span', { class: 'metric__label' });
  const num = h('span', { class: 'metric__num' });
  const unit = h('span', { class: 'metric__unit' });
  const value = h('span', { class: 'metric__value' }, num, unit);
  const fill = h('div', { class: 'metric__fill' });
  const bar = h('div', { class: 'metric__bar', role: 'meter', 'aria-valuemin': 0, 'aria-valuemax': 100 }, fill);
  const hint = h('span', { class: 'metric__hint' });
  const el = h('div', { class: 'metric' }, label, value, bar, hint);

  function render() {
    const hasPct = p.percent != null && isFinite(p.percent);
    const level = p.level || (hasPct ? percentLevel(p.percent) : null);
    el.className = `metric${p.size === 'sm' ? ' metric--sm' : ''}${level ? ` metric--${level}` : ''}`;
    label.textContent = p.label ?? '';
    const v = p.value == null || p.value === '' ? DASH : (typeof p.value === 'number' ? fmtNumber(p.value, p.digits) : String(p.value));
    num.textContent = v;
    unit.textContent = p.value == null || !p.unit ? '' : p.unit;
    bar.hidden = !hasPct;
    if (hasPct) {
      const pct = Math.max(0, Math.min(100, p.percent));
      fill.style.width = `${pct}%`;
      bar.setAttribute('aria-valuenow', String(Math.round(pct)));
      bar.setAttribute('aria-label', `${p.label ?? ''}: ${Math.round(pct)} %`);
    }
    hint.textContent = p.hint ?? '';
    hint.hidden = !p.hint;
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
