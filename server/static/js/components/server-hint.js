import { h } from '../core/dom.js';

/**
 * Hinweis statt gesperrtem Knopf (P15, Konzept 2.1).
 * createServerHint({ feature: { label, status, hint, detail }, onMore?, onDismiss?, compact? })
 * → { el, update(patch) }.
 * - status "limited":      „Volle Funktion mit Server-Modul“ (Info-Farbe), Text = detail
 * - status "unavailable":  „Nur mit Server-Modul möglich“ (Warnfarbe), Text = detail
 * - status "full"/fehlt:   el bleibt leer und versteckt
 * onMore: Knopf „Mehr erfahren“ (z. B. Einstellungen → Server-Modul); onDismiss: „Ausblenden“.
 */
export function createServerHint(props = {}) {
  let p = { ...props };
  const el = h('div', { class: 'server-hint', role: 'note' });
  function render() {
    const f = p.feature;
    el.replaceChildren();
    if (!f || !f.status || f.status === 'full') { el.hidden = true; return; }
    el.hidden = false;
    const locked = f.status === 'unavailable';
    el.className = `server-hint server-hint--${locked ? 'locked' : 'limited'}${p.compact ? ' server-hint--compact' : ''}`;
    el.append(
      h('span', { class: 'server-hint__icon', 'aria-hidden': 'true' }, locked ? '⊘' : 'ⓘ'),
      h('span', { class: 'server-hint__text' },
        h('strong', null, `${f.label}: `),
        h('span', { class: 'server-hint__label' }, f.hint || (locked ? 'Nur mit Server-Modul möglich' : 'Volle Funktion mit Server-Modul')),
        f.detail ? h('span', { class: 'server-hint__detail' }, ` · ${f.detail}`) : null),
      p.onMore ? h('button', { type: 'button', class: 'btn btn--flat server-hint__more', onclick: p.onMore }, 'Mehr erfahren') : null,
      p.onDismiss ? h('button', { type: 'button', class: 'btn btn--flat server-hint__close', 'aria-label': `Hinweis zu ${f.label} ausblenden`, title: 'Ausblenden', onclick: p.onDismiss }, '×') : null,
    );
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
