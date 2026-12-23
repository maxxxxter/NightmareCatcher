import { h, svg, uid } from '../core/dom.js';
import { fmtBps, fmtNumber, isStale, percentLevel, severityLevel, DASH } from '../core/format.js';

/**
 * Tacho für den internen Verkehr (Uplinks, Ports, APs), Konzept Abschnitt 10.
 * Bogen 270° mit runden Enden, Spur in border, Füllung als Verlauf down → up;
 * ab warnPct warning, ab critPct error. Mitte: große Zahl + „↓ rx“ / „↑ tx“.
 * Ohne Link-Geschwindigkeit bleibt der Bogen leer und die Mitte zeigt die Rate.
 *
 * createGauge({ label, sublabel?, warnPct?: 70, critPct?: 90, size?: 's'|'m'|'l' })
 *   → { el, update({ utilizationPct|null, rxBps, txBps, linkMbps|null, level? }), configure(patch), destroy() }
 * mount(el, opts) hängt den Tacho an el an und liefert dasselbe Objekt (Vertrag aus dem Konzept).
 * level ('ok'|'warning'|'critical'|'error'|'unknown') vom Server hat Vorrang vor den Schwellen.
 * level 'unknown' mit Werten = veraltet: grauer Bogen, Hinweis „Daten veraltet“, keine Schwellenfarbe
 * (data-level="stale").
 */
const SIZES = { s: 104, m: 156, l: 208 };
const START = 135, SWEEP = 270;

function arcPath(cx, cy, r, from, sweep) {
  const rad = d => (d * Math.PI) / 180;
  const x1 = cx + r * Math.cos(rad(from)), y1 = cy + r * Math.sin(rad(from));
  const x2 = cx + r * Math.cos(rad(from + sweep)), y2 = cy + r * Math.sin(rad(from + sweep));
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r} ${r} 0 ${sweep > 180 ? 1 : 0} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
}

/** Rate kompakt in Zahl + Einheit zerlegen (kbit/s, Mbit/s, Gbit/s). */
function splitRate(bps) {
  const s = fmtBps(bps);
  const i = s.lastIndexOf(' ');
  return i > 0 ? [s.slice(0, i), s.slice(i + 1)] : [s, ''];
}

export function createGauge(props = {}) {
  let o = { label: '', sublabel: '', warnPct: 70, critPct: 90, size: 'm', ...props };
  let d = { utilizationPct: null, rxBps: null, txBps: null, linkMbps: null, level: null };
  const gid = uid('gauge-grad');
  const stroke = 14;
  const box = 120; const r = (box - stroke) / 2 - 2; const c = box / 2;
  const path = arcPath(c, c, r, START, SWEEP);

  const stopA = svg('stop', { offset: '0', style: 'stop-color: var(--c-down)' });
  const stopB = svg('stop', { offset: '1', style: 'stop-color: var(--c-up)' });
  const grad = svg('linearGradient', { id: gid, x1: '0', y1: '1', x2: '1', y2: '0' }, stopA, stopB);
  const track = svg('path', { d: path, class: 'gauge__track', 'stroke-width': stroke, pathLength: 100 });
  const fill = svg('path', { d: path, class: 'gauge__fill', 'stroke-width': stroke, pathLength: 100, stroke: `url(#${gid})`, 'stroke-dasharray': '100 100', 'stroke-dashoffset': 100 });
  const art = svg('svg', { class: 'gauge__arc', viewBox: `0 0 ${box} ${box}`, 'aria-hidden': 'true' }, svg('defs', {}, grad), track, fill);

  const num = h('span', { class: 'gauge__num' });
  const unit = h('span', { class: 'gauge__unit' });
  const rx = h('span', { class: 'gauge__rx' });
  const tx = h('span', { class: 'gauge__tx' });
  const center = h('div', { class: 'gauge__center' }, h('div', { class: 'gauge__value' }, num, unit), h('div', { class: 'gauge__rates' }, rx, tx));
  const dial = h('div', { class: 'gauge__dial' }, art, center);
  const label = h('div', { class: 'gauge__label' });
  const sub = h('div', { class: 'gauge__sublabel' });
  const staleEl = h('div', { class: 'gauge__stale', hidden: true }, 'Daten veraltet');
  const el = h('div', { class: 'gauge', role: 'meter', 'aria-valuemin': 0, 'aria-valuemax': 100 }, dial, label, sub, staleEl);

  function level() {
    if (isStale(d)) return 'stale';
    if (d.level) { const l = severityLevel(d.level); if (l !== 'info') return l; }
    if (d.utilizationPct == null) return 'unknown';
    return percentLevel(d.utilizationPct, o.warnPct, o.critPct);
  }

  function render() {
    const px = SIZES[o.size] || SIZES.m;
    el.className = `gauge gauge--${o.size}`;
    el.style.setProperty('--gauge-size', `${px}px`);
    label.textContent = o.label || '';
    sub.textContent = o.sublabel || '';
    sub.title = o.sublabel || '';
    sub.hidden = !o.sublabel;

    const pct = d.utilizationPct != null && isFinite(d.utilizationPct) && d.linkMbps !== 0 ? Math.max(0, Math.min(100, d.utilizationPct)) : null;
    const lvl = level();
    el.dataset.level = lvl;
    if (pct == null) {
      fill.setAttribute('stroke-dashoffset', '100');
      const peak = Math.max(d.rxBps ?? -1, d.txBps ?? -1);
      const [n, u] = peak >= 0 ? splitRate(peak) : [DASH, ''];
      num.textContent = n; unit.textContent = u;
    } else {
      fill.setAttribute('stroke-dashoffset', String(100 - pct));
      num.textContent = fmtNumber(pct, pct < 10 && pct > 0 ? 1 : 0); unit.textContent = '%';
    }
    fill.setAttribute('stroke', lvl === 'stale' ? 'var(--c-muted)' : lvl === 'warning' ? 'var(--c-warning)' : lvl === 'error' ? 'var(--c-error)' : `url(#${gid})`);
    staleEl.hidden = lvl !== 'stale';
    if (lvl === 'stale') el.title = 'Daten veraltet: letzter bekannter Wert, der Controller liefert gerade nichts Neues.';
    else el.removeAttribute('title');
    rx.textContent = `↓ ${d.rxBps == null ? DASH : fmtBps(d.rxBps)}`;
    tx.textContent = `↑ ${d.txBps == null ? DASH : fmtBps(d.txBps)}`;

    if (pct == null) el.removeAttribute('aria-valuenow'); else el.setAttribute('aria-valuenow', String(Math.round(pct)));
    const parts = [o.label, o.sublabel].filter(Boolean).join(', ');
    const link = d.linkMbps ? `Link ${fmtBps(d.linkMbps * 1e6)}` : 'Link-Geschwindigkeit unbekannt';
    el.setAttribute('aria-label', `${parts}: ${lvl === 'stale' ? 'Daten veraltet, zuletzt ' : ''}${pct == null ? 'Auslastung unbekannt' : `${Math.round(pct)} % ausgelastet`}, empfangen ${fmtBps(d.rxBps)}, senden ${fmtBps(d.txBps)}, ${link}`);
    el.setAttribute('aria-valuetext', pct == null ? `${fmtBps(Math.max(d.rxBps ?? 0, d.txBps ?? 0))}` : `${Math.round(pct)} %`);
  }
  render();
  return {
    el,
    update(patch) { d = { ...d, ...patch }; render(); },
    configure(patch) { o = { ...o, ...patch }; render(); },
    destroy() {},
  };
}

export function mount(el, opts) {
  const g = createGauge(opts);
  el.append(g.el);
  return g;
}
