// Hilfen für Seitenmodule (B2).
import { h } from './dom.js';
import { createCard } from '../components/card.js';
import { createEmpty } from '../components/empty.js';

/** Seitenkopf: Titel und Nebentext in muted. */
export function pageHeader(title, subtitle) {
  return h('div', { class: 'page-head' }, h('h1', null, title), subtitle ? h('span', { class: 'page-head__sub' }, subtitle) : null);
}

/**
 * Platzhalterseite, solange das zuständige Paket die Seite noch nicht gebaut hat.
 * placeholderPage({ title, subtitle, paket: 'P6', text, links: [{ label, href }] }) → Seitenmodul
 */
export function placeholderPage({ title, subtitle, paket, text, links = [] }) {
  return {
    title,
    ranges: false,
    mount(el) {
      const card = createCard({
        title,
        status: { level: 'info', label: `kommt mit ${paket}` },
        body: createEmpty({
          icon: 'soon',
          title: 'Diese Seite ist im Aufbau',
          text,
        }).el,
        footer: links.length ? h('span', null, ...links.flatMap((l, i) => [i ? ' · ' : '', h('a', { href: l.href }, l.label)])) : null,
      });
      el.append(pageHeader(title, subtitle), h('div', { class: 'grid' }, h('div', { class: 'span-12' }, card.el)));
    },
    update() {},
    unmount() {},
  };
}
