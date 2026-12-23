// Latenz-Histogramm der Seite „Geräte“ (P7): Balken per DOM/CSS, Farbe var(--c-ping).
// Kandidat für eine gemeinsame Komponente (siehe Änderungswunsch Basis im PR).
import { h, replace } from '../../core/dom.js';
import { fmtMs, fmtNumber, fmtPercent } from '../../core/format.js';

const PCTS = [['p50', 'p50_ms'], ['p95', 'p95_ms'], ['p99', 'p99_ms']];

function bucketLabel(prev, le) {
  if (le == null) return `> ${fmtNumber(prev)}`;
  if (prev == null) return `< ${fmtNumber(le)}`;
  return `${fmtNumber(prev)}–${fmtNumber(le)}`;
}

/** Buckets [{le_ms,count}] → [{label, lo, hi, count, share}] inkl. Überlauf über dem letzten le_ms. */
export function buckets(stat) {
  const src = (stat.histogram || []).filter(b => b && isFinite(b.le_ms)).sort((a, b) => a.le_ms - b.le_ms);
  const sum = src.reduce((a, b) => a + (b.count || 0), 0);
  const total = Math.max(sum, stat.count || 0);
  const out = src.map((b, i) => ({ lo: i ? src[i - 1].le_ms : null, hi: b.le_ms, count: b.count || 0 }));
  if (total > sum && src.length) out.push({ lo: src[src.length - 1].le_ms, hi: null, count: total - sum });
  // leere Randbalken oben abschneiden (aber mindestens 4 Balken zeigen)
  while (out.length > 4 && out[out.length - 1].count === 0) out.pop();
  return out.map(b => ({ ...b, label: bucketLabel(b.lo, b.hi), share: total ? (b.count / total) * 100 : 0 }));
}

/**
 * createHistogram({ stat }) → { el, update({ stat }) }
 * stat = LatencyStat aus der API (p50_ms, p95_ms, p99_ms, max_ms, count, histogram).
 */
export function createHistogram(props = {}) {
  let p = { ...props };
  const el = h('div', { class: 'pg-devices-hist' });

  function render() {
    const stat = p.stat || {};
    const bs = buckets(stat);
    const max = Math.max(1, ...bs.map(b => b.share));
    // Perzentil-Marken: in welchem Balken liegt p50/p95/p99?
    const marks = new Map();
    for (const [name, key] of PCTS) {
      const v = stat[key];
      if (v == null || !isFinite(v)) continue;
      const i = bs.findIndex(b => b.hi == null || v <= b.hi);
      if (i >= 0) marks.set(i, [...(marks.get(i) || []), name]);
    }
    const summary = bs.map(b => `${b.label} ms: ${fmtPercent(b.share)}`).join(', ');
    const bars = h('div', {
      class: 'pg-devices-hist__bars', role: 'img',
      'aria-label': `Verteilung der Antwortzeiten zu ${stat.target || 'Ziel'}: ${summary}`,
    }, bs.map((b, i) => h('div', { class: 'pg-devices-hist__col', title: `${b.label} ms: ${fmtNumber(b.count)} Messungen (${fmtPercent(b.share, 1)})` },
      h('div', { class: 'pg-devices-hist__marks' }, (marks.get(i) || []).map(m => h('span', { class: `pg-devices-hist__mark pg-devices-hist__mark--${m}` }, m))),
      h('span', { class: 'pg-devices-hist__share' }, b.share >= 0.5 ? fmtPercent(b.share) : (b.count ? '<1 %' : '')),
      h('div', { class: 'pg-devices-hist__track' },
        h('div', { class: 'pg-devices-hist__bar', style: { height: `${b.count ? Math.max(2, (b.share / max) * 100) : 0}%` } })),
      h('span', { class: 'pg-devices-hist__label' }, b.label))));
    const stats = h('dl', { class: 'pg-devices-hist__stats' },
      PCTS.map(([name, key]) => h('div', { class: `pg-devices-hist__stat pg-devices-hist__stat--${name}` },
        h('dt', null, name), h('dd', { class: 'num' }, fmtMs(stat[key])))),
      h('div', { class: 'pg-devices-hist__stat' }, h('dt', null, 'max'), h('dd', { class: 'num' }, fmtMs(stat.max_ms))),
      h('div', { class: 'pg-devices-hist__stat' }, h('dt', null, 'Messungen'), h('dd', { class: 'num' }, fmtNumber(stat.count))));
    replace(el, stats, bs.length ? bars : null, bs.length ? h('div', { class: 'pg-devices-hist__axis', 'aria-hidden': 'true' }, 'Antwortzeit in ms') : null);
  }
  render();
  return { el, update(patch) { p = { ...p, ...patch }; render(); } };
}
