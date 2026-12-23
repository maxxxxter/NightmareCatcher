// Gemeinsame Bausteine für Übersicht und Störungen (P6): Diagnose-Ansicht, Marker-Knopf,
// Stil laden, Beispieldaten-Zeitverschiebung. Die Seite „Störungen“ importiert von hier.
import { h, replace } from '../../core/dom.js';
import { DEMO } from '../../core/api.js';
import { fmtTime, fmtRelative, fmtNumber, severityLevel, DASH } from '../../core/format.js';
import { createChip } from '../../components/index.js';
import { confidenceInfo, shiftTimestamps, DEMO_ANCHOR } from './logic.js';

/** Seiteneigene CSS-Datei einmalig einbinden. */
export function useStyle(href) {
  if (document.querySelector(`link[data-pg-style="${href}"]`)) return;
  document.head.append(h('link', { rel: 'stylesheet', href, 'data-pg-style': href }));
}

/** Im Demo-Modus die Zeitstempel der Beispieldaten auf „jetzt“ ziehen; sonst unverändert. */
export function demoTime(data) {
  if (!DEMO || !data) return data;
  return shiftTimestamps(data, Math.round(Date.now() / 1000 - DEMO_ANCHOR));
}

/** Server-Ampel (ok|warning|critical|unknown) → Oberflächen-Stufe (ok|warning|error|unknown). */
export function uiLevel(level) {
  const l = severityLevel(level);
  return l === 'info' ? 'unknown' : l;
}

const EVIDENCE_KIND = { event: 'Ereignis', metric: 'Messwert', traceroute: 'Traceroute', rule: 'Regel', hint: 'Hinweis' };

function evidenceValue(ev) {
  if (ev.value == null || !isFinite(ev.value)) return null;
  const digits = Math.abs(ev.value) < 10 && ev.value % 1 ? 1 : 0;
  return `${fmtNumber(ev.value, digits)}${ev.unit ? ` ${ev.unit}` : ''}`;
}

/**
 * Diagnose in einem Satz mit Belegen.
 * createDiagnosis({ onIncident?(id), showIncidentLink?: true }) → { el, update(diagnosis|null, { note? }) }
 */
export function createDiagnosis(opts = {}) {
  const o = { showIncidentLink: true, ...opts };
  const dot = h('span', { class: 'pg-p6-diag__dot', 'aria-hidden': 'true' });
  const sentence = h('p', { class: 'pg-p6-diag__text', 'aria-live': 'polite' });
  const meta = h('div', { class: 'pg-p6-diag__meta' });
  const affected = h('div', { class: 'pg-p6-diag__affected' });
  const evidence = h('div', { class: 'pg-p6-diag__evidence' });
  const note = h('p', { class: 'pg-p6-diag__note' });
  const el = h('div', { class: 'pg-p6-diag' }, h('div', { class: 'pg-p6-diag__head' }, dot, sentence), meta, affected, evidence, note);

  function update(d, extra = {}) {
    const lvl = d ? uiLevel(d.level) : 'unknown';
    el.dataset.level = lvl;
    sentence.textContent = d ? d.text : 'Noch keine Diagnose verfügbar';

    const bits = [];
    if (d && d.since_ts != null && lvl !== 'ok') bits.push(h('span', null, `Seit ${fmtTime(d.since_ts)} (${fmtRelative(d.since_ts)})`));
    const ci = d ? confidenceInfo(d.confidence) : null;
    if (ci && lvl !== 'ok') bits.push(h('span', { title: 'Wie sicher sich die Diagnose ist' }, `Sicherheit ${ci.label} (${ci.pct} %)`));
    if (d && d.incident_id != null && o.showIncidentLink) {
      bits.push(h('a', { href: `#/incidents/${encodeURIComponent(d.incident_id)}`, onclick: o.onIncident ? (e) => { e.preventDefault(); o.onIncident(d.incident_id); } : null }, 'Störung ansehen →'));
    }
    replace(meta, bits.flatMap((b, i) => (i ? [h('span', { class: 'pg-p6-sep', 'aria-hidden': 'true' }, '·'), b] : [b])));
    meta.hidden = !bits.length;

    const aff = (d && d.affected) || [];
    replace(affected, aff.length ? [h('span', { class: 'pg-p6-label' }, 'Betroffen'), ...aff.map(a => createChip({ level: 'unknown', label: a, plain: true }).el)] : []);
    affected.hidden = !aff.length;

    const evs = (d && d.evidence) || [];
    if (evs.length) {
      replace(evidence,
        h('div', { class: 'pg-p6-label' }, 'Belege'),
        h('ul', { class: 'pg-p6-evidence' }, evs.map(ev => h('li', { class: 'pg-p6-evidence__item', 'data-kind': ev.kind },
          h('span', { class: 'pg-p6-evidence__kind' }, EVIDENCE_KIND[ev.kind] || ev.kind || DASH),
          h('span', { class: 'pg-p6-evidence__text' }, ev.text),
          evidenceValue(ev) ? h('b', { class: 'pg-p6-evidence__value num' }, evidenceValue(ev)) : null,
          ev.ts != null ? h('time', { class: 'pg-p6-evidence__time' }, fmtTime(ev.ts)) : null))));
    } else evidence.replaceChildren();
    evidence.hidden = !evs.length;

    note.textContent = extra.note || '';
    note.hidden = !extra.note;
  }
  update(null);
  return { el, update };
}

/**
 * Knopf „Jetzt ruckelt es“: setzt einen Marker mit Analyse-Schnappschuss (POST /api/v2/mark).
 * Solange der Endpunkt 501 liefert, fällt er auf den v1-Marker /api/mark zurück.
 * createMarkButton({ api, onDone?(ergebnis) }) → { el (Knopf), panel (Formular/Rückmeldung) }
 */
export function createMarkButton({ api, onDone } = {}) {
  const input = h('input', { type: 'text', class: 'pg-p6-mark__input', maxlength: 200, placeholder: 'Was ruckelt? (optional, z. B. Videocall hängt)', 'aria-label': 'Notiz zum Marker' });
  const send = h('button', { type: 'submit', class: 'btn btn--primary' }, 'Markieren');
  const cancel = h('button', { type: 'button', class: 'btn' }, 'Abbrechen');
  const form = h('form', { class: 'pg-p6-mark__form' }, input, send, cancel);
  const msg = h('p', { class: 'pg-p6-mark__msg', role: 'status' });
  const panel = h('div', { class: 'pg-p6-mark', hidden: true }, form, msg);
  const btn = h('button', { type: 'button', class: 'btn pg-p6-mark__btn', 'aria-expanded': 'false', title: 'Zeitpunkt markieren und Messwerte sichern' }, 'Jetzt ruckelt es');

  function open(show) {
    panel.hidden = !show; form.hidden = !show ? true : false;
    btn.setAttribute('aria-expanded', String(show));
    if (show) { msg.textContent = ''; input.value = ''; input.focus(); }
  }
  btn.addEventListener('click', () => open(panel.hidden || form.hidden));
  cancel.addEventListener('click', () => { open(false); btn.focus(); });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    send.disabled = true; msg.textContent = 'Wird markiert …'; msg.dataset.level = '';
    const body = { note: input.value.trim() };
    let res = null; let legacy = false;
    try {
      if (DEMO) res = { status: 'ok', ts: Date.now() / 1000, event_id: 999, context_count: 4, incident_id: 31, commands: [19] };
      else {
        try { res = await api.post('/api/v2/mark', body); } catch (err) {
          if (!err.notImplemented) throw err;
          legacy = true; res = await api.post('/api/mark', body);
        }
      }
      const parts = [`Markiert um ${fmtTime(res.ts)}.`];
      if (res.context_count) parts.push(`${res.context_count} Messwerte gesichert.`);
      if (res.commands && res.commands.length) parts.push('Traceroute angestoßen.');
      if (res.incident_id != null) parts.push('Der Marker gehört jetzt zur offenen Störung.');
      if (legacy) parts.push('Die Analyse folgt, sobald die Diagnose-Engine läuft.');
      if (DEMO) parts.push('(Beispieldaten, nichts gespeichert)');
      msg.textContent = parts.join(' ');
      msg.dataset.level = 'ok';
      form.hidden = true;
      btn.setAttribute('aria-expanded', 'false');
      if (onDone) onDone(res);
    } catch (err) {
      msg.textContent = `Marker konnte nicht gesetzt werden: ${err.message || err}`;
      msg.dataset.level = 'error';
    } finally { send.disabled = false; }
  });
  return { el: btn, panel };
}
