// Node-Tests für die Korrekturen aus dem Oberflächen-Review (P10-D3).
// Aufruf über test_ui_p10.py oder: node --test tests/ui_p10/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isStale } from '../../server/static/js/core/format.js';
import { trafficStatus } from '../../server/static/js/pages/overview/logic.js';

test('isStale: nur „unknown“ mit noch vorhandener Auslastung ist veraltet', () => {
  assert.equal(isStale({ level: 'unknown', utilization_pct: 42 }), true);
  assert.equal(isStale({ level: 'unknown', utilizationPct: 0 }), true);
  assert.equal(isStale({ level: 'unknown', utilization_pct: null, rx_bps: 5 }), false); // ohne Link: normal
  assert.equal(isStale({ level: 'ok', utilization_pct: 42 }), false);
  assert.equal(isStale(null), false);
});

test('trafficStatus: veraltete Werte sind nicht „Normal“', () => {
  assert.equal(trafficStatus([{ level: 'ok', utilization_pct: 5 }]).label, 'Normal');
  assert.equal(trafficStatus([{ level: 'unknown', utilization_pct: 95 }]).label, 'Daten veraltet');
  assert.equal(trafficStatus([{ level: 'unknown', utilization_pct: 95 }]).level, 'unknown');
  assert.equal(trafficStatus([{ level: 'ok', utilization_pct: 5 }, { level: 'unknown', utilization_pct: 9 }]).label, 'Daten veraltet');
  assert.equal(trafficStatus([{ level: 'warning', utilization_pct: 75 }, { level: 'unknown', utilization_pct: 9 }]).level, 'warning');
  assert.equal(trafficStatus([{ level: 'critical' }]).label, 'Überlastet');
  assert.equal(trafficStatus([{ level: 'unknown', utilization_pct: null, rx_bps: 1 }]).label, 'Normal');
});

import { incidentFloor, worstIncidentLevel, incidentLevel } from '../../server/static/js/pages/overview/logic.js';

test('incidentFloor: scope.floor oder scope.floors', () => {
  assert.equal(incidentFloor({ scope: { floor: 'EG' } }), 'EG');
  assert.equal(incidentFloor({ scope: { floors: ['EG', '1.OG'] } }), 'EG, 1.OG');
  assert.equal(incidentFloor({ scope: {} }), '');
  assert.equal(incidentFloor(null), '');
});

test('Störungs-Ampel folgt inc.level', () => {
  assert.equal(incidentLevel({ status: 'open', level: 'critical' }), 'error');
  assert.equal(worstIncidentLevel([{ status: 'open', level: 'warning' }, { status: 'open', level: 'critical' }]), 'error');
  assert.equal(worstIncidentLevel([{ status: 'open', level: 'warning' }]), 'warning');
  assert.equal(worstIncidentLevel([]), 'unknown');
});

test('errorMessage: FastAPI-422 mit detail-Array liefert die erste msg', async () => {
  globalThis.location ??= { search: '' };
  globalThis.document ??= { addEventListener() {}, hidden: false };
  const { errorMessage } = await import('../../server/static/js/core/api.js');
  assert.equal(errorMessage({ detail: [{ loc: ['path', 'id'], msg: 'Input should be a valid integer', type: 'int_parsing' }] }, 422), 'Input should be a valid integer');
  assert.equal(errorMessage({ detail: 'Nicht gefunden' }, 404), 'Nicht gefunden');
  assert.equal(errorMessage({ message: 'kaputt' }, 500), 'kaputt');
  assert.equal(errorMessage('<html>', 502), 'HTTP 502');
  assert.equal(errorMessage(null, 500), 'HTTP 500');
});

import { dateMarks } from '../../server/static/js/pages/overview/logic.js';

test('dateMarks: Datum nur bei Tageswechsel', () => {
  const day = (d, hh) => new Date(2026, 11, d, hh, 0, 0).getTime() / 1000;
  assert.deepEqual(dateMarks([day(23, 8), day(23, 9)]), [false, false]);
  assert.deepEqual(dateMarks([day(22, 23), day(22, 23), day(23, 0), day(23, 1), day(24, 2)]), [true, false, true, false, true]);
  assert.deepEqual(dateMarks([]), []);
});

test('headersFor: Admin-Passwort nur an geschützte Pfade', async () => {
  globalThis.location ??= { search: '' };
  globalThis.document ??= { addEventListener() {}, hidden: false };
  const { headersFor } = await import('../../server/static/js/core/api.js');
  const paths = ['/api/v2/admin/', '/api/v2/notify/', '/api/v2/bridge/test'];
  const m = new Map([['X-Admin-Password', { value: 'x', paths }], ['X-Alle', { value: '1', paths: null }]]);
  assert.deepEqual(headersFor('/api/v2/admin/settings', m), { 'X-Admin-Password': 'x', 'X-Alle': '1' });
  assert.deepEqual(headersFor('/api/v2/notify/test', m), { 'X-Admin-Password': 'x', 'X-Alle': '1' });
  assert.deepEqual(headersFor('/api/v2/bridge/test', m), { 'X-Admin-Password': 'x', 'X-Alle': '1' });
  assert.deepEqual(headersFor('/api/v2/overview?range=24h', m), { 'X-Alle': '1' });
  assert.deepEqual(headersFor('/api/v2/bridge/status', m), { 'X-Alle': '1' });
  assert.deepEqual(headersFor('/api/v2/administration', m), { 'X-Alle': '1' });
});
