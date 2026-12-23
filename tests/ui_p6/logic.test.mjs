// Node-Tests für js/pages/overview/logic.js (P6). Aufruf über test_p6_pages.py oder: node --test tests/ui_p6/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../../server/static/js/pages/overview/logic.js';

test('shiftTimestamps verschiebt nur Zeitfelder, auch verschachtelt', () => {
  const o = { ts: 100, opened_ts: 50, closed_ts: null, value: 100, items: [{ ts: 1, rx_bps: 5, history: [{ ts: 2 }] }], first_seen: 3 };
  L.shiftTimestamps(o, 10);
  assert.deepEqual(o, { ts: 110, opened_ts: 60, closed_ts: null, value: 100, items: [{ ts: 11, rx_bps: 5, history: [{ ts: 12 }] }], first_seen: 13 });
});

test('confidenceInfo', () => {
  assert.equal(L.confidenceInfo(null), null);
  assert.deepEqual(L.confidenceInfo(0.78), { pct: 78, label: 'hoch' });
  assert.deepEqual(L.confidenceInfo(0.5), { pct: 50, label: 'mittel' });
  assert.deepEqual(L.confidenceInfo(0.2), { pct: 20, label: 'gering' });
  assert.equal(L.confidenceInfo(3).pct, 100);
});

test('incidentDuration und incidentLevel', () => {
  assert.equal(L.incidentDuration({ opened_ts: 100, closed_ts: 160 }), 60);
  assert.equal(L.incidentDuration({ opened_ts: 100, closed_ts: null }, 400), 300);
  assert.equal(L.incidentDuration(null), null);
  assert.equal(L.incidentLevel({ status: 'closed' }), 'ok');
  assert.equal(L.incidentLevel({ status: 'open' }), 'warning');
});

test('topUplinks: höchste Auslastung zuerst, ohne Prozent nach Rate, höchstens n, keine Ports', () => {
  const items = [
    { device_mac: 'a', port_idx: null, is_uplink: true, utilization_pct: 10, rx_bps: 1, tx_bps: 1 },
    { device_mac: 'b', port_idx: null, is_uplink: true, utilization_pct: null, rx_bps: 900, tx_bps: 1 },
    { device_mac: 'c', port_idx: null, is_uplink: true, utilization_pct: 80, rx_bps: 1, tx_bps: 1 },
    { device_mac: 'd', port_idx: 3, is_uplink: false, utilization_pct: 99, rx_bps: 1, tx_bps: 1 },
    { device_mac: 'e', port_idx: null, is_uplink: true, utilization_pct: null, rx_bps: 5, tx_bps: 2000 },
  ];
  assert.deepEqual(L.topUplinks(items, 4).map(i => i.device_mac), ['c', 'a', 'e', 'b']);
  assert.equal(L.topUplinks(items, 2).length, 2);
  assert.deepEqual(L.topUplinks(null), []);
  assert.equal(L.throughputKey({ device_mac: 'x', port_idx: null }), 'x|up');
});

test('filterEvents und filterIncidents', () => {
  const ev = [{ severity: 'critical', category: 'packet_loss', device_name: 'A', floor: 'EG' }, { severity: 'info', category: 'jitter', device_name: 'B', floor: '1.OG' }];
  assert.equal(L.filterEvents(ev, { severity: 'critical' }).length, 1);
  assert.equal(L.filterEvents(ev, { severity: 'critical,info' }).length, 2);
  assert.equal(L.filterEvents(ev, { floor: '1.OG', device: 'B' }).length, 1);
  assert.equal(L.filterEvents(ev, { category: 'x' }).length, 0);
  const inc = [{ id: 1, status: 'closed', opened_ts: 1 }, { id: 2, status: 'open', opened_ts: 5 }];
  assert.deepEqual(L.filterIncidents(inc, '').map(i => i.id), [2, 1]);
  assert.deepEqual(L.filterIncidents(inc, 'closed').map(i => i.id), [1]);
});

test('analyzeHops erkennt Verzögerung am Gateway, Sprung, Verlust und Ausfall', () => {
  const wifi = L.analyzeHops([{ hop: 1, rtt_ms: [38, 45, 41] }, { hop: 2, rtt_ms: [47, 52, 49] }]);
  assert.equal(wifi[0].flag, 'jump');
  assert.equal(wifi[1].flag, null);
  assert.ok(Math.abs(wifi[0].avg - 41.33) < 0.01);
  const r = L.analyzeHops([
    { hop: 1, ip: '192.168.1.1', rtt_ms: [0.6, 0.5, 0.7] },
    { hop: 2, rtt_ms: [null, null, null] },
    { hop: 3, rtt_ms: [88, null, 96] },
    { hop: 4, rtt_ms: [10, 11, 12] },
    { hop: 5, rtt_ms: [60, 61, 62] },
  ]);
  assert.deepEqual(r.map(x => x.flag), [null, 'timeout', 'loss', null, null]);
  assert.equal(r[1].lost, 3);
  assert.equal(r[2].min, 88);
  const j = L.analyzeHops([{ hop: 1, rtt_ms: [1] }, { hop: 2, rtt_ms: [30] }, { hop: 3, rtt_ms: [31] }]);
  assert.deepEqual(j.map(x => x.flag), [null, 'jump', null]);
});

test('buildTimeline sortiert Beginn, Einträge, Ende', () => {
  const tl = L.buildTimeline({ opened_ts: 10, closed_ts: 50, events: [{ ts: 30 }, { ts: 10 }], traceroutes: [{ ts: 20 }] });
  assert.deepEqual(tl.map(x => `${x.kind}@${x.ts}`), ['open@10', 'event@10', 'traceroute@20', 'event@30', 'close@50']);
  assert.deepEqual(L.buildTimeline(null), []);
  assert.equal(L.timelinePos(15, 10, 20), 50);
  assert.equal(L.timelinePos(99, 10, 20), 100);
  assert.equal(L.timelinePos(5, 10, 10), 0);
});

test('mergeOptions behält bisherige Werte', () => {
  assert.deepEqual(L.mergeOptions(['B'], [{ floor: 'A' }, { floor: null }, { floor: 'B' }], 'floor'), ['A', 'B']);
});
