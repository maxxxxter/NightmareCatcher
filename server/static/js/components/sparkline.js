import { h } from '../core/dom.js';
import { onThemeChange } from '../core/theme.js';
import { resolveColor, fitCanvas, segments, smoothPath, normPoint } from './canvas-util.js';

/**
 * Sparkline (schmaler Verlauf ohne Achsen, z. B. Ping-Verlauf unter einer Kennzahl).
 * createSparkline({ data: number[] | [[ts, v], …], color?: 'ping', fill?: 0.18,
 *                   height?: 28, max?, ariaLabel? }) → { el, update(patch), destroy() }
 * null-Werte erzeugen eine Lücke.
 */
export function createSparkline(props = {}) {
  let p = { color: 'ping', fill: 0.18, height: 28, ...props };
  const canvas = h('canvas', { role: 'img' });
  const el = h('div', { class: 'sparkline' }, canvas);

  function draw() {
    const { ctx, w, h: hgt } = fitCanvas(canvas, p.height);
    const raw = (p.data || []).map((d, i) => (typeof d === 'number' || d == null ? [i, d] : normPoint(d)));
    const vals = raw.map(d => d[1]).filter(v => v != null && isFinite(v));
    canvas.setAttribute('aria-label', p.ariaLabel || (vals.length ? `Verlauf, zuletzt ${vals[vals.length - 1]}` : 'Verlauf: keine Daten'));
    if (!vals.length) return;
    const x0 = raw[0][0], x1 = raw[raw.length - 1][0] || 1;
    const max = p.max ?? (Math.max(...vals) * 1.1 || 1);
    const X = x => 2 + ((x - x0) / ((x1 - x0) || 1)) * (w - 4);
    const Y = v => hgt - 2 - (v / max) * (hgt - 4);
    const color = resolveColor(p.color, canvas);
    const segs = segments(raw.map(d => (d[1] == null ? null : [X(d[0]), Y(Math.min(d[1], max))])));
    for (const seg of segs) {
      if (p.fill) {
        ctx.beginPath(); smoothPath(ctx, seg); ctx.lineTo(seg[seg.length - 1][0], hgt); ctx.lineTo(seg[0][0], hgt); ctx.closePath();
        ctx.globalAlpha = p.fill; ctx.fillStyle = color; ctx.fill(); ctx.globalAlpha = 1;
      }
      ctx.beginPath(); smoothPath(ctx, seg); ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.stroke();
    }
  }
  let raf = 0;
  const redraw = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { if (el.isConnected) draw(); }); };
  const ro = new ResizeObserver(redraw); ro.observe(el);
  const off = onThemeChange(redraw);
  redraw();
  return { el, update(patch) { p = { ...p, ...patch }; redraw(); }, destroy() { ro.disconnect(); off(); } };
}
