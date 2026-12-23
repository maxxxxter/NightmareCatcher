import { h, replace, uid } from '../core/dom.js';
import { createChip } from './chip.js';

/**
 * Karte mit Kopfzeile (fetter Titel, Nebeninfo in muted, rechts Status-Chip).
 * createCard({
 *   title, subtitle?, status?: { level, label? } | null,
 *   actions?: Node[],          // rechts neben dem Chip, z. B. Zeitraumknöpfe
 *   body?: Node | Node[],      // Inhalt; später über card.body erreichbar
 *   footer?: string | Node,
 *   onClick?: () => void,      // ganze Karte klickbar (mit Tastatur: Enter/Leertaste)
 *   ariaLabel?, span?: 3|4|6|8|12
 * }) → { el, body, update(patch), setBody(...nodes) }
 */
export function createCard(props = {}) {
  let p = { ...props };
  const titleId = uid('card-title');
  const title = h('h2', { class: 'card__title', id: titleId });
  const subtitle = h('span', { class: 'card__subtitle' });
  const actions = h('div', { class: 'card__actions' });
  const chip = createChip();
  const body = h('div', { class: 'card__body' });
  const foot = h('div', { class: 'card__foot' });
  const head = h('header', { class: 'card__head' }, h('div', { class: 'card__titles' }, title, subtitle), actions);
  const el = h('section', { class: 'card', 'aria-labelledby': titleId }, head, body, foot);

  if (p.onClick) {
    el.classList.add('card--clickable');
    el.tabIndex = 0;
    el.setAttribute('role', 'link');
    el.addEventListener('click', (e) => { if (!e.target.closest('button, a, input, select')) p.onClick(e); });
    el.addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === el) { e.preventDefault(); p.onClick(e); } });
  }
  if (p.body) replace(body, p.body);

  function render() {
    title.textContent = p.title ?? '';
    subtitle.textContent = p.subtitle ?? '';
    subtitle.title = p.subtitle ? String(p.subtitle) : '';
    subtitle.hidden = !p.subtitle;
    replace(actions, p.actions || [], p.status ? chip.el : null);
    if (p.status) chip.update({ level: p.status.level, label: p.status.label, title: p.status.title });
    head.hidden = !p.title && !p.status && !(p.actions && p.actions.length);
    if (p.footer) replace(foot, p.footer); else foot.replaceChildren();
    foot.hidden = !p.footer;
    el.className = el.className.replace(/\bspan-\d+\b/g, '').trim();
    if (p.span) el.classList.add(`span-${p.span}`);
    if (p.ariaLabel) el.setAttribute('aria-label', p.ariaLabel);
  }
  render();
  return {
    el, body,
    update(patch) { p = { ...p, ...patch }; render(); },
    setBody(...nodes) { replace(body, nodes); },
  };
}
