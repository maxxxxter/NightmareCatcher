import { h, cssVar, uid } from '../core/dom.js';
import { fmtNumber, fmtTime, toDate, RANGES } from '../core/format.js';
import { onThemeChange } from '../core/theme.js';
import { createRangeSelect } from './range.js';
import { resolveColor, colorCss, fitCanvas, segments, smoothPath, niceCeil, normPoint, axisFont } from './canvas-util.js';

/**
 * Flächen-/Liniendiagramm auf Canvas im Stil des Speed-Monitors:
 * gefüllte Fläche (Deckkraft je Serie), Linien 2 px rund und geglättet,
 * 4 Rasterlinien, Grenzlinie gestrichelt in „plan“, Zeitachse.
 *
 * createChart({
 *   series: [{ id, label, color: 'down'|'up'|'ping'|'ok'|… oder CSS-Farbe,
 *              data: [[ts, wert|null], …] oder [{ ts, value }, …],
 *              fill?: 0.28 | 0.18 | 0 (Deckkraft der Fläche, 0 = nur Linie), smooth?: true }],
 *   format?: (v) => string      // Werte in Tooltip und y-Achse, Standard fmtNumber
 *   unit?: 'ms'                 // Kurzform, falls kein format
 *   yMin?: 0, yMax?: auto, limit?: { value, label }   // gestrichelte Grenzlinie
 *   xFrom?, xTo?                // Zeitfenster in Sekunden; sonst aus range oder Daten
 *   range?: '24h', ranges?: true | string[], onRange?: (r) => void   // Zeitraumknöpfe im Kopf
 *   title?: string              // kleine Überschrift links im Kopf (optional)
 *   height?: 180, legend?: auto (ab 2 Serien), empty?: 'Keine Daten im Zeitraum', ariaLabel?
 * }) → { el, update(patch), redraw(), destroy() }
 */
export function createChart(props = {}) {
  let p = { height: 180, yMin: 0, empty: 'Keine Daten im Zeitraum', ...props };
  const canvas = h('canvas', { tabindex: 0, role: 'img' });
  const tip = h('div', { class: 'chart__tip', hidden: true, 'aria-hidden': 'true' });
  const emptyEl = h('div', { class: 'chart__empty', hidden: true });
  const box = h('div', { class: 'chart' }, canvas, tip, emptyEl);
  const legend = h('div', { class: 'chart__legend' });
  const head = h('div', { class: 'chart-wrap__head' });
  const live = h('div', { class: 'sr-only', 'aria-live': 'polite', id: uid('chart-live') });
  const el = h('div', { class: 'chart-wrap' }, head, box, live);
  let rangeSel = null;
  let hoverIdx = null;   // Index in der Zeitachse der ersten Serie mit Daten
  let geom = null;

  function fmt(v) {
    if (p.format) return p.format(v);
    return p.unit ? `${fmtNumber(v, v < 10 ? 1 : 0)} ${p.unit}` : fmtNumber(v, v < 10 ? 1 : 0);
  }

  function renderHead() {
    head.replaceChildren();
    if (p.title) head.append(h('span', { class: 'card__subtitle' }, p.title));
    const series = p.series || [];
    const showLegend = p.legend ?? series.length > 1;
    legend.replaceChildren(...(showLegend ? series.map(s => h('span', { class: 'chart__legend-item' },
      h('span', { class: 'chart__swatch', style: { background: colorCss(s.color) } }), s.label || s.id)) : []));
    if (showLegend) head.append(legend);
    if (p.ranges) {
      const list = Array.isArray(p.ranges) ? p.ranges : Object.keys(RANGES);
      if (!rangeSel) rangeSel = createRangeSelect({ value: p.range, ranges: list, onChange: (r) => { p.range = r; p.onRange && p.onRange(r); } });
      rangeSel.update({ value: p.range });
      head.append(rangeSel.el);
    }
    head.hidden = !head.childNodes.length;
  }

  function prepared() {
    return (p.series || []).map(s => ({ ...s, pts: (s.data || []).map(normPoint).filter(d => isFinite(d[0])).sort((a, b) => a[0] - b[0]) }));
  }

  function draw() {
    const series = prepared();
    const all = series.flatMap(s => s.pts);
    const vals = all.map(d => d[1]).filter(v => v != null && isFinite(v));
    const { ctx, w, h: hgt } = fitCanvas(canvas, p.height);
    const now = Date.now() / 1000;
    let xTo = p.xTo ?? (p.range && RANGES[p.range] ? now : (all.length ? all[all.length - 1][0] : now));
    let xFrom = p.xFrom ?? (p.range && RANGES[p.range] ? xTo - RANGES[p.range] : (all.length ? Math.min(...all.map(d => d[0])) : xTo - 3600));
    if (xTo <= xFrom) xTo = xFrom + 1;

    emptyEl.hidden = vals.length > 0;
    emptyEl.textContent = p.empty;
    const yMax = p.yMax ?? niceCeil(Math.max(...vals, p.limit ? p.limit.value : 0, 0) * 1.1 || 1);
    const yMin = p.yMin ?? Math.min(0, ...vals);

    ctx.font = axisFont(canvas);
    const labelW = Math.max(...[0, 1, 2, 3].map(i => ctx.measureText(fmt(yMin + (yMax - yMin) * i / 3)).width));
    const padL = Math.ceil(labelW) + 10, padR = 8, padT = 8, padB = 20;
    const plotW = Math.max(10, w - padL - padR), plotH = Math.max(10, hgt - padT - padB);
    const X = t => padL + ((t - xFrom) / (xTo - xFrom)) * plotW;
    const Y = v => padT + plotH - ((v - yMin) / (yMax - yMin || 1)) * plotH;
    geom = { X, Y, padL, padT, plotW, plotH, xFrom, xTo, series };

    const grid = cssVar('--c-grid', canvas); const muted = cssVar('--c-muted', canvas);
    // 4 Rasterlinien mit Beschriftung
    ctx.lineWidth = 1; ctx.strokeStyle = grid; ctx.fillStyle = muted; ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
    for (let i = 0; i <= 3; i++) {
      const v = yMin + (yMax - yMin) * i / 3; const y = Math.round(Y(v)) + 0.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + plotW, y); ctx.stroke();
      ctx.fillText(fmt(v), padL - 6, y);
    }
    // Zeitachse
    ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    for (const t of timeTicks(xFrom, xTo, plotW)) {
      ctx.fillText(tickLabel(t, xTo - xFrom), X(t), padT + plotH + 6);
    }
    // Grenzlinie
    if (p.limit && isFinite(p.limit.value)) {
      const y = Math.round(Y(p.limit.value)) + 0.5;
      ctx.save(); ctx.setLineDash([5, 4]); ctx.strokeStyle = cssVar('--c-plan', canvas); ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + plotW, y); ctx.stroke(); ctx.restore();
      if (p.limit.label) { ctx.fillStyle = cssVar('--c-plan', canvas); ctx.textAlign = 'left'; ctx.textBaseline = 'bottom'; ctx.fillText(p.limit.label, padL + 4, y - 3); }
    }
    // Serien: erst alle Flächen, dann alle Linien
    ctx.save(); ctx.beginPath(); ctx.rect(padL, padT - 2, plotW, plotH + 4); ctx.clip();
    for (const s of series) {
      const fill = s.fill ?? 0;
      if (!fill) continue;
      const color = resolveColor(s.color, canvas);
      for (const seg of segments(s.pts.map(d => (d[1] == null ? null : [X(d[0]), Y(d[1])])))) {
        ctx.beginPath(); smoothPath(ctx, seg, s.smooth !== false);
        ctx.lineTo(seg[seg.length - 1][0], Y(Math.max(yMin, 0))); ctx.lineTo(seg[0][0], Y(Math.max(yMin, 0))); ctx.closePath();
        ctx.globalAlpha = fill; ctx.fillStyle = color; ctx.fill(); ctx.globalAlpha = 1;
      }
    }
    ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    for (const s of series) {
      ctx.strokeStyle = resolveColor(s.color, canvas);
      for (const seg of segments(s.pts.map(d => (d[1] == null ? null : [X(d[0]), Y(d[1])])))) {
        ctx.beginPath(); smoothPath(ctx, seg, s.smooth !== false); ctx.stroke();
      }
    }
    ctx.restore();
    drawHover(ctx);
    canvas.setAttribute('aria-label', p.ariaLabel || summary(series));
  }

  function summary(series) {
    const parts = series.map((s) => {
      const v = s.pts.map(d => d[1]).filter(x => x != null);
      if (!v.length) return `${s.label || s.id}: keine Daten`;
      const avg = v.reduce((a, b) => a + b, 0) / v.length;
      return `${s.label || s.id}: Minimum ${fmt(Math.min(...v))}, Mittel ${fmt(avg)}, Maximum ${fmt(Math.max(...v))}, zuletzt ${fmt(v[v.length - 1])}`;
    });
    return `Diagramm. ${parts.join('. ')}. Pfeiltasten zeigen einzelne Werte.`;
  }

  function axisSeries() { return geom && (geom.series.find(s => s.pts.length) || null); }

  function drawHover(ctx) {
    const base = axisSeries();
    if (hoverIdx == null || !base) { tip.hidden = true; return; }
    const t = base.pts[Math.min(hoverIdx, base.pts.length - 1)][0];
    const x = geom.X(t);
    ctx.save(); ctx.strokeStyle = cssVar('--c-muted', canvas); ctx.globalAlpha = 0.6; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, geom.padT); ctx.lineTo(Math.round(x) + 0.5, geom.padT + geom.plotH); ctx.stroke(); ctx.restore();
    const rows = [];
    for (const s of geom.series) {
      const d = nearest(s.pts, t); if (!d || d[1] == null) continue;
      const color = resolveColor(s.color, canvas);
      ctx.beginPath(); ctx.fillStyle = color; ctx.arc(geom.X(d[0]), geom.Y(d[1]), 3.5, 0, Math.PI * 2); ctx.fill();
      rows.push(h('div', { class: 'chart__tip-row' }, h('span', { class: 'chart__swatch', style: { background: color } }), s.label || s.id, h('b', null, fmt(d[1]))));
    }
    const range = geom.xTo - geom.xFrom;
    tip.replaceChildren(h('div', { class: 'chart__tip-time' }, range > 86400 ? `${toDate(t).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' })} ${fmtTime(t)}` : fmtTime(t, { seconds: range <= 3600 })), ...rows);
    tip.hidden = false;
    const bw = box.clientWidth; const tw = tip.offsetWidth || 140;
    tip.style.left = `${Math.min(Math.max(4, x + 12), bw - tw - 4)}px`;
    tip.style.top = '6px';
    live.textContent = tip.textContent;
  }

  function nearest(pts, t) {
    if (!pts.length) return null;
    let lo = 0, hi = pts.length - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (pts[m][0] < t) lo = m; else hi = m; }
    return Math.abs(pts[lo][0] - t) <= Math.abs(pts[hi][0] - t) ? pts[lo] : pts[hi];
  }

  function onMove(e) {
    const base = axisSeries(); if (!base) return;
    const rect = canvas.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const t = geom.xFrom + ((x - geom.padL) / geom.plotW) * (geom.xTo - geom.xFrom);
    const d = nearest(base.pts, t);
    hoverIdx = base.pts.indexOf(d);
    draw();
  }
  canvas.addEventListener('pointermove', onMove);
  canvas.addEventListener('pointerleave', () => { hoverIdx = null; draw(); });
  canvas.addEventListener('blur', () => { hoverIdx = null; draw(); });
  canvas.addEventListener('keydown', (e) => {
    const base = axisSeries(); if (!base) return;
    const n = base.pts.length;
    if (e.key === 'ArrowRight') hoverIdx = hoverIdx == null ? n - 1 : Math.min(n - 1, hoverIdx + 1);
    else if (e.key === 'ArrowLeft') hoverIdx = hoverIdx == null ? n - 1 : Math.max(0, hoverIdx - 1);
    else if (e.key === 'Home') hoverIdx = 0;
    else if (e.key === 'End') hoverIdx = n - 1;
    else if (e.key === 'Escape') hoverIdx = null;
    else return;
    e.preventDefault(); draw();
  });

  let raf = 0;
  const redraw = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { if (el.isConnected) draw(); }); };
  const ro = new ResizeObserver(redraw);
  ro.observe(box);
  const offTheme = onThemeChange(() => { renderHead(); redraw(); });

  renderHead();
  redraw();
  return {
    el,
    update(patch) { p = { ...p, ...patch }; renderHead(); redraw(); },
    redraw,
    destroy() { ro.disconnect(); offTheme(); cancelAnimationFrame(raf); },
  };
}

const STEPS = [60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800];
function timeTicks(from, to, width) {
  const maxTicks = Math.max(2, Math.floor(width / 70));
  const step = STEPS.find(s => (to - from) / s <= maxTicks) || STEPS[STEPS.length - 1];
  const tz = new Date(from * 1000).getTimezoneOffset() * 60;
  const out = [];
  for (let t = Math.ceil((from - tz) / step) * step + tz; t <= to; t += step) out.push(t);
  return out;
}
function tickLabel(t, span) {
  const d = toDate(t);
  if (span > 2 * 86400) return d.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' });
  return fmtTime(t);
}
