// Alle Komponenten an einer Stelle (B2). Seiten importieren von hier:
//   import { createCard, createChart } from '/static/js/components/index.js';
// Gemeinsame Form: createX(props) → { el, update(patch), destroy?() }.
export { createCard } from './card.js';
export { createChip } from './chip.js';
export { createMetric } from './metric.js';
export { createChart } from './chart.js';
export { createSparkline } from './sparkline.js';
export { createHeatmap } from './heatmap.js';
export { createTable } from './table.js';
export { createEventList } from './event-list.js';
export { createEmpty } from './empty.js';
export { createLights } from './lights.js';
export { createRangeSelect } from './range.js';
export { createGauge } from './gauge.js';
export { createServerHint } from './server-hint.js';
