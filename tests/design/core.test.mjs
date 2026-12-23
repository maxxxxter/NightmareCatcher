// Node-Tests für js/core (router, format). Aufruf über test_static_design.py oder: node --test tests/design/core.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildHash, parseHash } from '../../server/static/js/core/router.js';
import { categoryLabel } from '../../server/static/js/core/format.js';

test('buildHash lässt ":" lesbar, kodiert aber "/" "?" "#" und Leerzeichen', () => {
  assert.equal(buildHash('devices', ['aa:bb:cc:dd:ee:ff'], { range: '24h' }), '#/devices/aa:bb:cc:dd:ee:ff?range=24h');
  assert.equal(buildHash('x', ['a/b?c#d e']), '#/x/a%2Fb%3Fc%23d%20e');
});

test('parseHash ist die Umkehrung von buildHash', () => {
  for (const params of [['aa:bb:cc:dd:ee:ff'], ['a/b?c#d e', 'ä:ö'], ['42']]) {
    const r = parseHash(buildHash('devices', params, { range: '7d' }));
    assert.deepEqual(r, { page: 'devices', params, query: { range: '7d' } });
  }
  // alte Adressen mit %3A funktionieren weiter
  assert.deepEqual(parseHash('#/devices/aa%3Abb').params, ['aa:bb']);
});

test('categoryLabel kennt neue Kategorien ohne geladene Meta-Daten', () => {
  assert.equal(categoryLabel('internet_ping_timeout'), 'Internet-Ping: Zeitüberschreitung');
  assert.equal(categoryLabel('internet_ping_latency'), 'Internet-Ping: hohe Latenz');
  assert.equal(categoryLabel('port_speed'), 'Link-Geschwindigkeit gefallen');
  assert.equal(categoryLabel('wifi_signal'), 'WLAN-Signal schwach');
});
