// Formular-Zustand der Einstellungen-Seite (P8): gespeicherte Werte, Entwurf, Fehler.
// Schwellwert-Paare (…_warn/…_crit) werden gegeneinander geprüft; die Richtung
// ergibt sich aus den Empfehlungen (z. B. RSSI: Warnung -70 > kritisch -80).

/** Findet Schwellwert-Paare im Schema: [{ id, warn: spec, crit: spec, higherIsWorse }]. */
export function thresholdPairs(settings) {
  const by = new Map(settings.map(s => [s.key, s]));
  const pairs = [];
  for (const s of settings) {
    if (!/(^|_)warn(_|$)/.test(s.key)) continue;
    const critKey = s.key.replace(/(^|_)warn(_|$)/, '$1crit$2');
    const crit = by.get(critKey);
    if (!crit || crit.group !== s.group) continue;
    const higherIsWorse = Number(crit.default) >= Number(s.default);
    pairs.push({ id: s.key.replace(/(^|_)warn(_|$)/, '$1$2').replace(/__/, '_').replace(/^_|_$/g, ''), warn: s, crit, higherIsWorse });
  }
  return pairs;
}

/** Gemeinsame Beschriftung eines Paars: „Paketverlust Warnung“ → „Paketverlust“. */
export function pairLabel(pair) {
  return pair.warn.label.replace(/\s*Warnung\s*$/i, '').replace(/\s+Warnung\b/i, '').trim();
}

export function createForm(schema, { onChange } = {}) {
  const specs = new Map(schema.settings.map(s => [s.key, s]));
  const pairs = thresholdPairs(schema.settings);
  let saved = {};
  let draft = {};
  let fieldErrors = {};     // Eingabefehler je Schlüssel (vom Feld oder vom Server)
  let serverErrors = {};

  const equal = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  function isDirty(key) {
    const spec = specs.get(key);
    if (!spec) return false;
    if (spec.secret) return typeof draft[key] === 'string' && draft[key] !== '';
    return !equal(draft[key], saved[key]);
  }

  function pairErrors() {
    const out = {};
    for (const p of pairs) {
      const w = draft[p.warn.key]; const c = draft[p.crit.key];
      if (typeof w !== 'number' || typeof c !== 'number') continue;
      if (p.higherIsWorse && c <= w) out[p.crit.key] = 'Muss größer als die Warnschwelle sein';
      if (!p.higherIsWorse && c >= w) out[p.crit.key] = 'Muss kleiner als die Warnschwelle sein';
    }
    return out;
  }

  function errors() { return { ...pairErrors(), ...serverErrors, ...fieldErrors }; }
  function changed() { return [...specs.keys()].filter(isDirty); }

  const api = {
    specs, pairs,
    load(values) {
      saved = { ...values };
      draft = {};
      for (const [k, spec] of specs) draft[k] = spec.secret ? '' : structuredClone(values[k] ?? spec.default);
      fieldErrors = {}; serverErrors = {};
      onChange && onChange(null);
    },
    /** Entwurf aus früherem Besuch wiederherstellen (nur Schlüssel, die es noch gibt). */
    restore(prev) {
      if (!prev) return;
      for (const [k, v] of Object.entries(prev.draft || {})) if (specs.has(k)) draft[k] = v;
      fieldErrors = { ...(prev.fieldErrors || {}) };
      onChange && onChange(null);
    },
    snapshot() { return { draft: structuredClone(draft), fieldErrors: { ...fieldErrors } }; },
    value: (k) => draft[k],
    saved: (k) => saved[k],
    savedAll: () => ({ ...saved }),
    isDirty,
    error: (k) => errors()[k] || null,
    errors,
    changed,
    hasErrors() { return changed().some(k => errors()[k]) || Object.keys(fieldErrors).length > 0; },
    set(key, value, error = null) {
      draft[key] = value;
      if (error) fieldErrors[key] = error; else delete fieldErrors[key];
      delete serverErrors[key];
      onChange && onChange(key);
    },
    reset(key) { const s = specs.get(key); if (s) api.set(key, structuredClone(s.default)); },
    discard() { api.load(saved); },
    setServerErrors(errs) { serverErrors = { ...(errs || {}) }; onChange && onChange(null); },
    /** Teil-Objekt mit allen geänderten Schlüsseln für PUT /api/v2/admin/settings. */
    payload() {
      const out = {};
      for (const k of changed()) out[k] = draft[k];
      return out;
    },
  };
  return api;
}
