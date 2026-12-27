// Ausbaustufe in den Einstellungen (P15).
// - stageHint(group): Hinweis über einer Karte, deren Funktion in Stufe 1 eingeschränkt
//   oder gesperrt ist („Volle Funktion mit Server-Modul“ statt gesperrter Felder).
// - stagePanel(): Überblick in der Karte „Server-Modul“: aktuelle Stufe, was in welcher
//   Stufe geht, Knopf zum Einrichtungsassistenten.
// Beide folgen dem capabilities-Stand (core/capabilities.js) und geben { el, destroy } zurück.
import { h } from '../../core/dom.js';
import { getCapabilities, onCapabilities } from '../../core/capabilities.js';
import { createServerHint } from '../../components/server-hint.js';
import { openSetupWizard } from '../../setup/wizard.js';

/** Karte (Schema-Gruppe) → Funktion aus GET /api/v2/meta/capabilities. */
export const GROUP_FEATURES = {
  agents: 'agents',
  mail: 'reports_24_7',
  notify: 'notifications',
  watch: 'device_watch',
  lan: 'gauges',
};

export function stageHint(group) {
  const fid = GROUP_FEATURES[group];
  if (!fid) return null;
  const hint = createServerHint({ compact: true });
  const off = onCapabilities((caps) => hint.update({ feature: caps.features && caps.features[fid] }));
  return { el: hint.el, destroy: off };
}

const STATUS_TEXT = { full: 'voll', limited: 'eingeschränkt', unavailable: 'nur mit Server-Modul' };
const STATUS_LEVEL = { full: 'ok', limited: 'warning', unavailable: 'unknown' };

export function stagePanel({ onWizardDone } = {}) {
  const el = h('div', { class: 'pg-settings-stage' });
  const off = onCapabilities((caps) => {
    const server = caps.stage === 'server';
    const rows = Object.values(caps.features || {}).filter(f => f.status !== 'full' || f.requires_server_module);
    el.replaceChildren(
      h('div', { class: 'pg-settings-stage__head' },
        h('span', { class: `chip chip--${server ? 'ok' : 'info'}` }, server ? 'Heimnetz-Server' : 'Nur dieser PC'),
        h('span', { class: 'muted' }, server ? 'Alle Funktionen voll verfügbar.' : 'Eingeschränkte Funktionen laufen trotzdem, nur mit weniger Daten.')),
      !server && rows.length ? h('ul', { class: 'pg-settings-stage__list' }, rows.map(f => h('li', null,
        h('span', { class: `chip chip--plain chip--${STATUS_LEVEL[f.status] || 'unknown'}` }, STATUS_TEXT[f.status] || f.status),
        h('span', null, f.label, f.detail ? h('span', { class: 'muted' }, ` · ${f.detail}`) : null)))) : null,
      caps.access && caps.access.session ? h('div', { class: 'row' },
        h('button', { type: 'button', class: 'btn', onclick: () => openSetupWizard({ caps: getCapabilities(), onDone: onWizardDone }) }, 'Einrichtungsassistent öffnen')) : null,
    );
  });
  return { el, destroy: off };
}
