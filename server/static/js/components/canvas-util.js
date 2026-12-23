// Gemeinsame Zeichenhilfen für chart.js und sparkline.js (B2, intern).
import { cssVar } from '../core/dom.js';

/** Farbe aus Token-Namen ('down', 'ping', 'ok' …) oder CSS-Farbe direkt. */
export function resolveColor(c, el, fallback = '--c-accent') {
  if (!c) return cssVar(fallback, el);
  if (/^(#|rgb|hsl|color)/.test(c)) return c;
  const v = cssVar(c.startsWith('--') ? c : `--c-${c.replace(/_/g, '-')}`, el);
  return v || cssVar(fallback, el);
}

/** Dieselbe Farbe als CSS-Wert (für DOM-Elemente wie Legenden). */
export function colorCss(c) {
  if (!c) return 'var(--c-accent)';
  if (/^(#|rgb|hsl|color|var)/.test(c)) return c;
  return `var(${c.startsWith('--') ? c : `--c-${c.replace(/_/g, '-')}`})`;
}

/** Canvas an Containergröße und Pixeldichte anpassen; liefert Kontext + CSS-Maße. */
export function fitCanvas(canvas, height) {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(10, canvas.parentElement.clientWidth);
  const hgt = height;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(hgt * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(hgt * dpr);
  }
  canvas.style.height = `${hgt}px`;
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, hgt);
  return { ctx, w, h: hgt };
}

/**
 * Geglätteter Linienzug (Quadratik durch Mittelpunkte: kein Überschwingen über
 * die Messwerte hinaus). points: [[x,y]...], null-Einträge trennen Abschnitte.
 * Ruft für jeden Abschnitt draw(segmentPoints) nach dem Pfadaufbau.
 */
export function segments(points) {
  const out = []; let cur = [];
  for (const pt of points) {
    if (pt == null) { if (cur.length) out.push(cur); cur = []; } else cur.push(pt);
  }
  if (cur.length) out.push(cur);
  return out;
}

export function smoothPath(ctx, pts, smooth = true) {
  ctx.moveTo(pts[0][0], pts[0][1]);
  if (pts.length === 1) { ctx.lineTo(pts[0][0] + 0.01, pts[0][1]); return; }
  if (!smooth || pts.length < 3) { for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]); return; }
  for (let i = 1; i < pts.length - 1; i++) {
    const mx = (pts[i][0] + pts[i + 1][0]) / 2; const my = (pts[i][1] + pts[i + 1][1]) / 2;
    ctx.quadraticCurveTo(pts[i][0], pts[i][1], mx, my);
  }
  const last = pts[pts.length - 1];
  ctx.lineTo(last[0], last[1]);
}

/** „Schöne“ Obergrenze für die y-Achse. */
export function niceCeil(v) {
  if (!(v > 0)) return 1;
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  const f = v / exp;
  const nf = f <= 1 ? 1 : f <= 1.5 ? 1.5 : f <= 2 ? 2 : f <= 3 ? 3 : f <= 5 ? 5 : f <= 7.5 ? 7.5 : 10;
  return nf * exp;
}

/** Datenpunkt normalisieren: [ts, v] oder { ts|t|x, value|v|y }. ts in Sekunden. */
export function normPoint(d) {
  if (Array.isArray(d)) return [Number(d[0]), d[1] == null ? null : Number(d[1])];
  if (d && typeof d === 'object') {
    const t = d.ts ?? d.t ?? d.x; const v = d.value ?? d.v ?? d.y;
    return [Number(t), v == null ? null : Number(v)];
  }
  return [NaN, null];
}

export function axisFont(el) {
  return `${cssVar('--fs-axis', el) || '8pt'} ${cssVar('--font-family', el) || 'sans-serif'}`;
}
