// Netzplan der Seite „Netz“ (P7): Baum Gateway → Switches → APs → Clients als SVG.
// Layout selbst gerechnet: Spalten je Baumtiefe von links nach rechts, Eltern mittig zu
// ihren Kindern. Clients eines Geräts stehen kompakt in einem Gruppenkasten (bei vielen
// Clients „+N weitere“ zum Aufklappen). Linien färben sich nach der Uplink-Auslastung des
// Kindknotens. Alle Texte aus dem Netz gehen als Textknoten in das SVG (nie innerHTML).
import { h, svg } from '../../core/dom.js';
import { fmtNumber, percentLevel, severityLevel, levelLabel, DASH } from '../../core/format.js';

export const WARN_PCT = 70;
export const CRIT_PCT = 90;

const NODE_W = 168;
const NODE_H = 50;
const COL_GAP = 88;
const STUB = 40;       // gerades Stück vor dem Kind: Platz für Port und Auslastung
const COL_W = NODE_W + COL_GAP;
const ROW_H = 22;
const GROUP_PAD = 5;
const V_GAP = 12;
const PAD = 8;
const GROUP_MAX = 4;   // bis zu so vielen Clients ohne Aufklappen

const INFRA = new Set(['gateway', 'switch', 'ap']);
const TYPE_ORDER = { gateway: 0, switch: 1, ap: 2 };
const BADGE = { gateway: 'GW', switch: 'SW', ap: 'AP' };
const TYPE_LABEL = { gateway: 'Gateway', switch: 'Switch', ap: 'Access Point', client: 'Client', agent: 'Agent', unknown: 'Unbekannt' };

export function isInfra(node) { return !!node && INFRA.has(node.type); }
export function typeLabel(t) { return TYPE_LABEL[t] || t || DASH; }
export function nodeLevel(node) { return severityLevel(node && node.level); }

/** Stufe der Linie nach Auslastung des Kindknotens (Uplink); null → unknown. */
export function utilLevel(pct) { return percentLevel(pct, WARN_PCT, CRIT_PCT); }

function byName(a, b) { return String(a.name || a.id).localeCompare(String(b.name || b.id), 'de', { numeric: true }); }

/** Kürzt einen SVG-Text, bis er in maxPx passt (nur wenn im Dokument gemessen werden kann). */
function fitText(textEl, full, maxPx) {
  textEl.textContent = full;
  if (!textEl.isConnected || typeof textEl.getComputedTextLength !== 'function') return;
  let len = textEl.getComputedTextLength();
  if (!len || len <= maxPx) return;
  let s = full;
  while (s.length > 1 && len > maxPx) {
    s = s.slice(0, -1);
    textEl.textContent = `${s.trimEnd()}…`;
    len = textEl.getComputedTextLength();
  }
}

function textWidth(t, fallback) {
  try { const w = t.getComputedTextLength(); return w || fallback; } catch { return fallback; }
}

function clientDetail(c) {
  const d = c.detail || {};
  if (d.is_wired) return c.port != null ? `Port ${c.port}` : 'LAN';
  if (d.rssi != null) return `${fmtNumber(d.rssi)} dBm`;
  if (d.band) return `${String(d.band).replace('.', ',')} GHz`;
  return '';
}

/**
 * createTopology({ onSelect(node), onOpen(node) }) → { el, update({ nodes, selected, showClients }), destroy() }
 * onSelect: Switch/AP/Gateway angeklickt; onOpen: Client/Agent angeklickt.
 */
export function createTopology(props = {}) {
  const p = { ...props };
  const expanded = new Set();     // Eltern-IDs mit aufgeklappter Client-Gruppe
  const el = h('div', { class: 'pg-network-topo' });
  let last = { nodes: [], selected: null, showClients: true };
  let focusKey = null;            // Fokus nach Neuaufbau wiederherstellen
  let narrow = false;             // schmal (mobil): eingerückte Liste statt SVG
  const NARROW_PX = 640;

  function restoreFocus() {
    if (!focusKey) return;
    const target = el.querySelector(`[data-key="${CSS.escape(focusKey)}"]`);
    if (target) target.focus({ preventScroll: true });
    focusKey = null;
  }

  /** Mobile Ansicht: Baum als eingerückte Liste, gleiche Farben und Klickziele. */
  function renderOutline(trees, selected) {
    const list = h('ul', { class: 'pg-network-outline', 'aria-label': 'Netzplan' });
    function rowNode(item) {
      const n = item.node;
      const lvl = nodeLevel(n);
      const pct = n.utilization_pct;
      const ul = utilLevel(pct);
      const fire = () => p.onSelect && p.onSelect(n);
      const btn = h('button', {
        type: 'button', class: `pg-network-outline__node pg-network-outline__node--${ul}${selected === n.id ? ' is-selected' : ''}`,
        'data-key': `n:${n.id}`, 'aria-pressed': String(selected === n.id), onclick: fire,
        title: n.detail && n.detail.model ? n.detail.model : null,
      },
      h('span', { class: `pg-network-outline__badge pg-network-outline__badge--${n.type}`, 'aria-hidden': 'true' }, BADGE[n.type] || '?'),
      h('span', { class: 'pg-network-outline__text' },
        h('span', { class: 'pg-network-outline__name' }, n.name || n.id),
        h('span', { class: 'pg-network-outline__meta' }, [n.floor, n.port != null ? `Port ${n.port}` : null].filter(Boolean).join(' · ') || typeLabel(n.type))),
      pct != null ? h('span', { class: `pg-network-outline__pct pg-network-outline__pct--${ul}` }, `${fmtNumber(pct)} %`) : null,
      h('span', { class: `pg-network-dotx pg-network-dotx--${lvl}`, title: levelLabel(lvl) }),
      h('span', { class: 'sr-only' }, `${typeLabel(n.type)}, ${levelLabel(lvl)}`));
      return btn;
    }
    function rowGroup(item) {
      const box = h('div', { class: `pg-network-outline__group${item.parent.type === 'ap' ? ' pg-network-outline__group--wifi' : ''}` });
      for (const c of item.visible) {
        const lvl = nodeLevel(c);
        box.append(h('button', { type: 'button', class: 'pg-network-outline__client', 'data-key': `c:${c.id}`, onclick: () => p.onOpen && p.onOpen(c) },
          h('span', { class: `pg-network-dotx pg-network-dotx--${lvl}`, title: levelLabel(lvl) }),
          c.type === 'agent' ? h('span', { class: 'pg-network-agent-tag pg-network-agent-tag--lead', title: 'Agent' }, 'A') : null,
          h('span', { class: 'pg-network-outline__cname' }, c.name || c.id),
          h('span', { class: 'pg-network-outline__cdetail' }, clientDetail(c))));
      }
      if (item.many) {
        const id = item.parent.id;
        box.append(h('button', {
          type: 'button', class: 'pg-network-outline__client pg-network-outline__more', 'data-key': `m:${id}`, 'aria-expanded': String(item.open),
          onclick: () => { if (expanded.has(id)) expanded.delete(id); else expanded.add(id); focusKey = `m:${id}`; render(); },
        }, item.open ? 'weniger zeigen' : `+${item.clients.length - item.visible.length} weitere`));
      }
      return box;
    }
    function walkO(item, parentUl) {
      const li = h('li', { class: 'pg-network-outline__item' }, item.kind === 'node' ? rowNode(item) : rowGroup(item));
      if (item.children.length) {
        const ul = h('ul', { class: 'pg-network-outline__kids' });
        item.children.forEach(c => walkO(c, ul));
        li.append(ul);
      }
      parentUl.append(li);
    }
    trees.forEach(t => walkO(t, list));
    el.classList.add('pg-network-topo--narrow');
    el.replaceChildren(list);
    restoreFocus();
  }

  function activate(e, fn) {
    if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return;
    e.preventDefault();
    fn();
  }

  function render() {
    const { nodes, selected, showClients } = last;
    const active = document.activeElement;
    if (active && el.contains(active) && active.dataset) focusKey = active.dataset.key || null;

    const byId = new Map(nodes.map(n => [n.id, n]));
    const kids = new Map();
    const roots = [];
    for (const n of nodes) {
      if (n.parent && byId.has(n.parent) && n.parent !== n.id) {
        if (!kids.has(n.parent)) kids.set(n.parent, []);
        kids.get(n.parent).push(n);
      } else roots.push(n);
    }

    // Baum aus Infrastruktur-Knoten und Client-Gruppen bauen
    const seen = new Set();
    function build(n, depth) {
      seen.add(n.id);
      const ch = (kids.get(n.id) || []).filter(c => !seen.has(c.id));
      const infra = ch.filter(isInfra).sort((a, b) => (TYPE_ORDER[a.type] - TYPE_ORDER[b.type]) || byName(a, b));
      const clients = ch.filter(c => !isInfra(c)).sort((a, b) => {
        const la = ['error', 'warning'].indexOf(nodeLevel(a)), lb = ['error', 'warning'].indexOf(nodeLevel(b));
        return ((lb === -1 ? -9 : -lb) - (la === -1 ? -9 : -la)) || byName(a, b);
      });
      const item = { kind: 'node', node: n, depth, w: NODE_W, h: NODE_H, children: [] };
      item.children = infra.map(c => build(c, depth + 1));
      if (showClients && clients.length) {
        clients.forEach(c => seen.add(c.id));
        const open = expanded.has(n.id);
        const many = clients.length > GROUP_MAX;
        const visible = !many || open ? clients : clients.slice(0, GROUP_MAX - 1);
        const rows = visible.length + (many ? 1 : 0);
        item.children.push({ kind: 'group', parent: n, clients, visible, many, open, depth: depth + 1, w: NODE_W, h: rows * ROW_H + GROUP_PAD * 2, children: [] });
      } else clients.forEach(c => seen.add(c.id));
      return item;
    }
    // Infrastruktur-Wurzeln zuerst, verwaiste Clients danach als eigene Gruppe
    const infraRoots = roots.filter(isInfra).sort((a, b) => (TYPE_ORDER[a.type] - TYPE_ORDER[b.type]) || byName(a, b));
    const trees = infraRoots.map(r => build(r, 0));
    const orphans = roots.filter(r => !isInfra(r) && !seen.has(r.id));
    if (showClients && orphans.length) {
      const pseudo = { id: '__orphans', name: 'Ohne Zuordnung' };
      const open = expanded.has(pseudo.id);
      const many = orphans.length > GROUP_MAX;
      const visible = !many || open ? orphans : orphans.slice(0, GROUP_MAX - 1);
      trees.push({ kind: 'group', parent: pseudo, orphan: true, clients: orphans, visible, many, open, depth: 0, w: NODE_W, h: (visible.length + (many ? 1 : 0)) * ROW_H + GROUP_PAD * 2, children: [] });
    }

    if (narrow) { renderOutline(trees, selected); return; }

    // Layout: Blätter untereinander, Eltern mittig zu den Kindern
    let maxDepth = 0;
    function layout(item, top) {
      maxDepth = Math.max(maxDepth, item.depth);
      item.x = PAD + item.depth * COL_W;
      if (!item.children.length) { item.y = top; return item.h; }
      let y = top;
      for (const c of item.children) { y += layout(c, y) + V_GAP; }
      const span = y - V_GAP - top;
      const first = item.children[0], lastC = item.children[item.children.length - 1];
      const mid = ((first.y + first.h / 2) + (lastC.y + lastC.h / 2)) / 2;
      item.y = Math.max(top, mid - item.h / 2);
      if (item.h > span) {
        // eigener Kasten höher als die Kinder: Kinder mittig verschieben
        const shift = (item.h - span) / 2;
        const move = (it) => { it.y += shift; it.children.forEach(move); };
        item.children.forEach(move);
        item.y = top;
        return item.h;
      }
      return span;
    }
    let y = PAD;
    for (const t of trees) y += layout(t, y) + V_GAP * 2;
    const height = Math.max(NODE_H + PAD * 2, y - V_GAP * 2 + PAD);
    const width = PAD * 2 + maxDepth * COL_W + NODE_W;

    const linesG = svg('g', { class: 'pg-network-topo__lines' });
    const labelsG = svg('g', { class: 'pg-network-topo__labels' });
    const nodesG = svg('g', { class: 'pg-network-topo__nodes' });
    const toFit = [];

    function drawLine(parent, child) {
      const x1 = parent.x + parent.w, y1 = parent.y + parent.h / 2;
      const x2 = child.x, y2 = child.y + Math.min(child.h, NODE_H) / 2;
      const xs = x2 - STUB;
      const dx = (xs - x1) / 2;
      const isGroup = child.kind === 'group';
      const pct = isGroup ? null : child.node.utilization_pct;
      const lvl = isGroup ? 'none' : utilLevel(pct);
      const width = pct == null ? 1.5 : 1.75 + Math.min(100, Math.max(0, pct)) / 100 * 3.25;
      const wireless = isGroup ? parent.node.type === 'ap' : false;
      linesG.append(svg('path', {
        d: `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${xs - dx} ${y2}, ${xs} ${y2} L ${x2} ${y2}`,
        class: `pg-network-link pg-network-link--${lvl}${wireless ? ' pg-network-link--wifi' : ''}`,
        'stroke-width': width.toFixed(2),
      }));
      if (!isGroup) {
        // Portnummer über, Auslastung unter der Linie, jeweils kurz vor dem Kindknoten
        if (child.node.port != null) {
          labelsG.append(svg('text', { x: x2 - 6, y: y2 - 6, 'text-anchor': 'end', class: 'pg-network-link__label' }, document.createTextNode(`Port ${child.node.port}`)));
        }
        if (pct != null) {
          labelsG.append(svg('text', { x: x2 - 6, y: y2 + 14, 'text-anchor': 'end', class: `pg-network-link__label pg-network-link__label--${lvl} pg-network-link__label--pct` }, document.createTextNode(`${fmtNumber(pct)} %`)));
        }
      }
    }

    function drawNode(item) {
      const n = item.node;
      const lvl = nodeLevel(n);
      const key = `n:${n.id}`;
      const box = svg('rect', { class: 'pg-network-node__box', width: item.w, height: item.h });
      const badge = svg('rect', { class: 'pg-network-node__badge', x: 8, y: 10, width: 30, height: 30 });
      const badgeText = svg('text', { class: 'pg-network-node__badge-text', x: 23, y: 25, 'text-anchor': 'middle', 'dominant-baseline': 'central' }, document.createTextNode(BADGE[n.type] || '?'));
      const name = svg('text', { class: 'pg-network-node__name', x: 46, y: 21 });
      const metaParts = n.floor ? [n.floor] : [typeLabel(n.type)];
      const meta = svg('text', { class: 'pg-network-node__meta', x: 46, y: 38 });
      const dot = svg('circle', { class: `pg-network-dot pg-network-dot--${lvl}`, cx: item.w - 12, cy: 13, r: 4.5 });
      const pct = n.utilization_pct;
      const pctLvl = utilLevel(pct);
      const pctText = pct != null ? svg('text', { class: `pg-network-node__pct pg-network-node__pct--${pctLvl}`, x: item.w - 8, y: 38, 'text-anchor': 'end' }, document.createTextNode(`${fmtNumber(pct)} %`)) : null;
      const label = [typeLabel(n.type), n.name || n.id, n.floor, levelLabel(lvl), pct != null ? `Uplink ${fmtNumber(pct)} % ausgelastet` : null, n.port != null ? `an Port ${n.port}` : null, 'Port-Ansicht öffnen'].filter(Boolean).join(', ');
      const g = svg('g', {
        class: `pg-network-node pg-network-node--${n.type}${selected && selected === n.id ? ' is-selected' : ''}`,
        transform: `translate(${item.x} ${item.y})`, tabindex: 0, role: 'button', 'aria-label': label,
        'aria-pressed': selected === n.id ? 'true' : 'false', 'data-key': key,
      }, svg('title', {}, document.createTextNode(`${n.name || n.id}${n.detail && n.detail.model ? ` · ${n.detail.model}` : ''}`)), box, badge, badgeText, name, meta, dot, pctText);
      const fire = () => p.onSelect && p.onSelect(n);
      g.addEventListener('click', e => activate(e, fire));
      g.addEventListener('keydown', e => activate(e, fire));
      nodesG.append(g);
      toFit.push([name, n.name || n.id, item.w - 46 - 20]);
      toFit.push([meta, metaParts.join(' · '), item.w - 46 - (pctText ? 44 : 10)]);
    }

    function drawGroup(item) {
      const parentId = item.parent.id;
      const g = svg('g', { class: 'pg-network-group', transform: `translate(${item.x} ${item.y})`, role: 'list', 'aria-label': `Clients an ${item.parent.name || parentId}` });
      g.append(svg('rect', { class: 'pg-network-group__box', width: item.w, height: item.h }));
      item.visible.forEach((c, i) => {
        const lvl = nodeLevel(c);
        const ry = GROUP_PAD + i * ROW_H;
        const key = `c:${c.id}`;
        const isAgent = c.type === 'agent';
        const detail = clientDetail(c);
        const row = svg('g', {
          class: `pg-network-client${isAgent ? ' pg-network-client--agent' : ''}`, transform: `translate(0 ${ry})`,
          tabindex: 0, role: 'link', 'data-key': key,
          'aria-label': [isAgent ? 'Agent' : 'Client', c.name || c.id, detail, levelLabel(lvl), 'Gerät öffnen'].filter(Boolean).join(', '),
        });
        row.append(svg('rect', { class: 'pg-network-client__hit', x: 2, y: 1, width: item.w - 4, height: ROW_H - 2 }));
        row.append(svg('circle', { class: `pg-network-dot pg-network-dot--${lvl}`, cx: 12, cy: ROW_H / 2, r: 3.5 }));
        let tx = 22;
        if (isAgent) {
          row.append(svg('rect', { class: 'pg-network-client__tag', x: tx, y: 5, width: 14, height: 12 }));
          row.append(svg('text', { class: 'pg-network-client__tag-text', x: tx + 7, y: ROW_H / 2, 'text-anchor': 'middle', 'dominant-baseline': 'central' }, document.createTextNode('A')));
          tx += 19;
        }
        const name = svg('text', { class: 'pg-network-client__name', x: tx, y: ROW_H / 2, 'dominant-baseline': 'central' });
        row.append(name);
        let dt = null;
        if (detail) {
          dt = svg('text', { class: 'pg-network-client__detail', x: item.w - 8, y: ROW_H / 2, 'text-anchor': 'end', 'dominant-baseline': 'central' }, document.createTextNode(detail));
          row.append(dt);
        }
        row.append(svg('title', {}, document.createTextNode([c.name || c.id, c.detail && c.detail.ip].filter(Boolean).join(' · '))));
        const fire = () => p.onOpen && p.onOpen(c);
        row.addEventListener('click', e => activate(e, fire));
        row.addEventListener('keydown', e => activate(e, fire));
        g.append(row);
        toFit.push([name, c.name || c.id, () => item.w - tx - 14 - (dt ? textWidth(dt, 56) : 0)]);
      });
      if (item.many) {
        const ry = GROUP_PAD + item.visible.length * ROW_H;
        const more = item.clients.length - item.visible.length;
        const key = `m:${parentId}`;
        const row = svg('g', {
          class: 'pg-network-client pg-network-client--more', transform: `translate(0 ${ry})`, tabindex: 0, role: 'button',
          'aria-expanded': item.open ? 'true' : 'false', 'data-key': key,
        });
        row.append(svg('rect', { class: 'pg-network-client__hit', x: 2, y: 1, width: item.w - 4, height: ROW_H - 2 }));
        row.append(svg('text', { class: 'pg-network-client__more', x: 22, y: ROW_H / 2, 'dominant-baseline': 'central' },
          document.createTextNode(item.open ? 'weniger zeigen' : `+${more} weitere`)));
        const fire = () => { if (expanded.has(parentId)) expanded.delete(parentId); else expanded.add(parentId); focusKey = key; render(); };
        row.addEventListener('click', e => activate(e, fire));
        row.addEventListener('keydown', e => activate(e, fire));
        g.append(row);
      }
      nodesG.append(g);
    }

    function walk(item) {
      if (item.kind === 'node') drawNode(item); else drawGroup(item);
      for (const c of item.children) { drawLine(item, c); walk(c); }
    }
    trees.forEach(walk);

    const root = svg('svg', {
      class: 'pg-network-topo__svg', width, height, viewBox: `0 0 ${width} ${height}`,
      role: 'group', 'aria-label': 'Netzplan',
    }, linesG, labelsG, nodesG);
    el.classList.remove('pg-network-topo--narrow');
    el.replaceChildren(root);
    for (const [t, full, max] of toFit) fitText(t, full, typeof max === 'function' ? max() : max);
    restoreFocus();
  }

  // Breite beobachten: unter NARROW_PX die Listenansicht
  const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(() => {
    const host = el.parentElement || el;
    const w = host.clientWidth;
    if (!w) return;
    const n = w < NARROW_PX;
    if (n !== narrow) { narrow = n; render(); }
  }) : null;

  return {
    el,
    /** Den Behälter beobachten, dessen Breite über die Ansicht entscheidet. */
    observe(host) { if (ro) ro.observe(host); const w = host.clientWidth; if (w) narrow = w < NARROW_PX; },
    update(patch) { last = { ...last, ...patch }; render(); },
    destroy() { if (ro) ro.disconnect(); el.replaceChildren(); },
  };
}
