# Design-System NightmareCatcher 2.0 (Paket B2)

Optik nach udm-wan-speed-monitor 2.0.9. Werte: `tokens.json` (für den Agenten) = `../css/tokens.css` (für die Weboberfläche).
Galerie mit allen Komponenten in allen Themes: `/static/dev/gallery.html`.

## Dateien
| Pfad | Inhalt |
|---|---|
| `css/tokens.css` | Farben, Schriftgrößen, Abstände, Radien je Theme (`[data-theme="unifi/hell/radler"]`) |
| `css/base.css` | Reset, Schrift, Fokus, Knöpfe `.btn`, Hilfsklassen `.muted .num .sr-only` |
| `css/layout.css` | Navigationsleiste, Inhalt, Statuszeile, Raster `.grid .span-3/4/6/8/12 .stack .row` |
| `css/components.css` | Klassen der Komponenten (nicht direkt variieren, JS-Fabriken nutzen) |
| `js/core/api.js` | `api.get/post/put/del`, `ApiError` (`status`, `notImplemented`, `unauthorized`), zentraler `poller`, Demo-Modus |
| `js/core/format.js` | `esc`, Zeiten (`fmtTime`, `fmtDateTime`, `fmtRelative`, `fmtDuration`), Zahlen (`fmtMs`, `fmtPercent`, `fmtBps`, `fmtDbm`), Stufen (`severityLevel`, `percentLevel`), `categoryLabel` |
| `js/core/router.js` | Hash-Routing `#/<seite>/<teil>?range=24h`: `parseHash`, `navigate`, `setQuery` |
| `js/core/theme.js` | `getTheme`, `setTheme(id/null)`, `onThemeChange` |
| `js/core/dom.js` | `h()` (setzt Text immer als Text, nie als HTML), `replace`, `uid`, `cssVar` |
| `js/core/page.js` | `pageHeader`, `placeholderPage` |
| `js/components/index.js` | alle Komponenten |

## Seitenvertrag
Jede Seite ist `js/pages/<id>/index.js` mit `export default { title, ranges?, fixtures?, sources?(ctx), mount(el, ctx), update(data, meta, ctx), route?(ctx), unmount() }`.
Details stehen oben in `js/app.js`. Seiten holen keine Daten mit eigenen Timern, sondern nennen ihre Quellen in `sources(ctx)`; der zentrale Poller holt sie in einem Takt und pausiert bei verstecktem Tab. Einmalige Aktionen (Marker setzen, Speichern) gehen direkt über `api.post`, danach `ctx.refresh()`.

## Komponenten
Alle haben die Form `createX(props) → { el, update(patch), destroy?() }`. Diagramme und Sparklines haben `destroy()`; in `unmount()` aufrufen.

| Fabrik | Wichtigste Props |
|---|---|
| `createCard` | `title, subtitle, status: {level,label}, actions, body, footer, onClick, span` |
| `createChip` | `level: ok/warning/error/info/unknown, label, plain` |
| `createMetric` | `label, value, unit, digits, percent (5-px-Balken, 70/90 %), level, hint, size: lg/sm` |
| `createChart` | `series: [{id,label,color,data:[[ts,v]],fill}], unit/format, limit:{value,label}, range, ranges, onRange, height` |
| `createSparkline` | `data, color, fill, height, max` |
| `createHeatmap` | `rows, cols, values[][], color, unit, max` |
| `createTable` | `columns: [{key,label,align,format,sortable,sortValue}], rows, sort, onRowClick, maxHeight, empty` |
| `createEventList` | `events: [{ts,severity,category,device_name,floor,source,message}], onClick, limit, maxHeight` |
| `createLights` | `items: [{id,label,level,detail,onClick}]` |
| `createEmpty` | `title, text, icon: ok/empty/error/soon/offline, action, compact` |
| `createRangeSelect` | `value, ranges, onChange` |
| `createGauge` / `mount(el, opts)` | Tacho: `label, sublabel, warnPct, critPct, size: s/m/l`; `update({utilizationPct, rxBps, txBps, linkMbps, level})` |

Farben in Props sind Token-Namen ohne Präfix (`down`, `up`, `ping`, `ok`, `warning`, `error`, `accent`, `plan`, `muted`).

## Regeln
- Keine festen Farben, Größen oder Schriften in Seiten, nur Tokens (`var(--c-…)`, `var(--fs-…)`). Für MAC, BSSID, IP und Log-Zeilen `var(--font-mono)` (oder Klasse `.mono`).
- Stufen heißen überall `ok / warning / error / info / unknown`; Server-Schweregrade über `severityLevel()` umsetzen.
- Texte aus dem Netz (Gerätenamen, Log-Zeilen) nur über `h()` oder `textContent` einsetzen, nie per `innerHTML`.
- Seiteneigene Stile in `js/pages/<id>/` als CSS-Datei, mit Präfix `.pg-<id>-`.
- Braucht eine Seite eine neue Komponente oder Änderung an einer bestehenden: lokal im eigenen Ordner bauen und im PR unter „Änderungswunsch Basis“ notieren.
