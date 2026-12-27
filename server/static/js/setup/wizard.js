// Einrichtungsassistent beim ersten Start (P15, Konzept 2.1).
//
// Erscheint, solange GET /api/v2/meta/capabilities `setup.completed: false` meldet und
// die Oberfläche am PC selbst mit Sitzung läuft (access.session). Danach jederzeit über
// Menü → „Einrichtungsassistent“ oder Einstellungen → Server-Modul.
//
// Schritte: 1 Stufe wählen (Nur dieser PC / Heimnetz-Server) → 2 UniFi (optional)
// → 3 Zugangsschutz (nur Heimnetz-Server) → 4 Fertig (Fenster oder Browser, Zusammenfassung).
// Gespeichert wird erst am Ende, gesammelt:
//   PUT  /api/v2/admin/settings   server_module_enabled, ui_open_mode, unifi_*
//   PUT  /api/v2/admin/password   (nur Heimnetz-Server, wenn eingegeben)
//   POST /api/v2/meta/setup       {completed: true, choice}
// „Später einrichten“ speichert nur {completed: true, choice: "skipped"}.
import { h, uid } from '../core/dom.js';
import { api, DEMO } from '../core/api.js';
import { refreshCapabilities } from '../core/capabilities.js';

const CSS_ID = 'nc-setup-css';
let openInstance = null;

function ensureCss() {
  if (document.getElementById(CSS_ID)) return;
  document.head.append(h('link', { id: CSS_ID, rel: 'stylesheet', href: new URL('./setup.css', import.meta.url).href }));
}

/** Liste der Funktionen je Stufe aus dem capabilities-Stand (local_status = Stufe 1). */
export function featureLists(caps) {
  const features = Object.entries((caps && caps.features) || {}).map(([id, f]) => ({ id, ...f, local: f.local_status || f.status }));
  return {
    localFull: features.filter(f => f.local === 'full'),
    localLimited: features.filter(f => f.local === 'limited'),
    serverOnly: features.filter(f => f.local === 'unavailable' || f.requires_server_module),
  };
}

/**
 * Öffnet den Assistenten als Dialog. Gibt eine Promise zurück, die nach Abschluss,
 * Überspringen oder Schließen erfüllt wird ({ done, choice }).
 * opts: { caps, onDone?(choice), api? (für Tests) }
 */
export function openSetupWizard({ caps, onDone } = {}) {
  if (openInstance) return openInstance.promise;
  ensureCss();
  const client = api;
  const draft = {
    stage: caps && caps.stage === 'server' ? 'server' : 'local',
    unifi: { unifi_controller_url: '', unifi_api_key: '', unifi_username: '', unifi_password: '', unifi_site: '' },
    password: '', password2: '',
    openMode: (caps && caps.ui && caps.ui.open_mode) || 'window',
  };
  const lists = featureLists(caps);
  const desktop = !!(caps && caps.ui && caps.ui.desktop);
  const firstRun = !(caps && caps.setup && caps.setup.completed);

  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  const titleId = uid('setup-title');
  const body = h('div', { class: 'setup__body' });
  const steps = h('ol', { class: 'setup__steps', 'aria-label': 'Schritte' });
  const foot = h('div', { class: 'setup__foot' });
  const msg = h('p', { class: 'setup__msg', role: 'alert', hidden: true });
  const dialog = h('div', { class: 'setup', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
    h('div', { class: 'setup__head' },
      h('img', { class: 'setup__logo', src: '/static/design/logo.svg', alt: '' }),
      h('div', null, h('div', { class: 'setup__kicker muted' }, 'Einrichtung'), h('h1', { class: 'setup__title', id: titleId }, 'Willkommen bei NightmareCatcher')),
      h('button', { type: 'button', class: 'btn btn--flat setup__x', 'aria-label': 'Assistent schließen', title: firstRun ? 'Später einrichten' : 'Schließen', onclick: () => (firstRun ? skip() : close(false)) }, '×')),
    steps, body, msg, foot);
  const overlay = h('div', { class: 'setup-overlay' }, dialog);
  const prevFocus = document.activeElement;

  const order = () => (draft.stage === 'server' ? ['stufe', 'unifi', 'zugang', 'fertig'] : ['stufe', 'unifi', 'fertig']);
  const LABELS = { stufe: 'Betriebsart', unifi: 'UniFi', zugang: 'Zugangsschutz', fertig: 'Fertig' };
  let step = 'stufe';
  let busy = false;

  function setMsg(text, level = 'error') {
    msg.hidden = !text; msg.textContent = text || ''; msg.className = `setup__msg setup__msg--${level}`;
  }

  function render() {
    setMsg(DEMO ? 'Beispieldaten: Der Assistent speichert hier nichts.' : '', 'info');
    const o = order();
    steps.replaceChildren(...o.map((id, i) => h('li', { class: ['setup__step', id === step && 'is-current', o.indexOf(step) > i && 'is-done'], 'aria-current': id === step ? 'step' : null },
      h('span', { class: 'setup__step-num' }, String(i + 1)), LABELS[id])));
    body.replaceChildren(...({ stufe: viewStage, unifi: viewUnifi, zugang: viewAccess, fertig: viewDone }[step])());
    const i = o.indexOf(step);
    const back = i > 0 ? h('button', { type: 'button', class: 'btn', onclick: () => go(o[i - 1]) }, 'Zurück') : null;
    const later = step === 'stufe' && firstRun ? h('button', { type: 'button', class: 'btn btn--flat', onclick: skip }, 'Später einrichten') : null;
    let next;
    if (step === 'fertig') next = h('button', { type: 'button', class: 'btn btn--primary', onclick: finish, disabled: busy }, busy ? 'Speichere …' : 'Einrichtung abschließen');
    else next = h('button', { type: 'button', class: 'btn btn--primary', onclick: () => { if (validate()) go(o[i + 1]); } }, 'Weiter');
    foot.replaceChildren(h('div', { class: 'setup__foot-left' }, later || back), h('div', { class: 'setup__foot-right' }, later ? back : null, next));
    const f = body.querySelector('[data-autofocus]') || body.querySelector('input, button');
    if (f) f.focus({ preventScroll: true });
  }

  function go(id) { step = id; render(); body.scrollTop = 0; }

  function validate() {
    if (step === 'zugang' && (draft.password || draft.password2)) {
      if (draft.password.length < 6) { setMsg('Das Passwort muss mindestens 6 Zeichen lang sein.'); return false; }
      if (draft.password !== draft.password2) { setMsg('Die beiden Passwörter stimmen nicht überein.'); return false; }
    }
    if (step === 'unifi') {
      const u = draft.unifi.unifi_controller_url.trim();
      if (u && !/^https?:\/\/\S+$/i.test(u)) { setMsg('Die Controller-Adresse beginnt mit https:// (z. B. https://192.168.1.1).'); return false; }
    }
    return true;
  }

  // ---------- Schritt 1: Betriebsart ----------
  function choice(id, title, tag, lead, items, foot) {
    const checked = draft.stage === id;
    return h('label', { class: ['setup-choice', checked && 'is-checked'] },
      h('input', { type: 'radio', name: 'setup-stage', value: id, checked, class: 'setup-choice__radio', 'data-autofocus': checked ? '' : null,
        onchange: () => { draft.stage = id; render(); } }),
      h('span', { class: 'setup-choice__head' }, h('span', { class: 'setup-choice__title' }, title), tag ? h('span', { class: 'chip chip--info chip--plain' }, tag) : null),
      h('span', { class: 'setup-choice__lead' }, lead),
      h('ul', { class: 'setup-choice__list' }, items),
      foot ? h('span', { class: 'setup-choice__foot muted' }, foot) : null);
  }
  const li = (mark, f, text) => h('li', { class: `setup-li setup-li--${mark}` }, h('span', { class: 'setup-li__mark', 'aria-hidden': 'true' }, { full: '✓', limited: '~', plus: '+' }[mark]),
    h('span', null, f.label, text ? h('span', { class: 'muted' }, ` · ${text}`) : null));

  function viewStage() {
    return [
      h('p', { class: 'setup__lead' }, 'NightmareCatcher findet heraus, warum es im Heimnetz hakt: WLAN, Switches, Geräte. Wähle, wie es auf diesem PC laufen soll. Du kannst das später jederzeit unter Einstellungen → Server-Modul ändern.'),
      h('div', { class: 'setup-choices', role: 'radiogroup', 'aria-label': 'Betriebsart' },
        choice('local', 'Nur dieser PC', 'Empfohlen zum Start',
          'Läuft nur an diesem PC. Keine Freigabe im Netz, kein Passwort, keine Firewall-Frage.',
          [...lists.localFull.filter(f => f.id !== 'settings').map(f => li('full', f)),
            ...lists.localLimited.map(f => li('limited', f, f.detail || 'eingeschränkt'))],
          'Gemessen und gemeldet wird, solange die App läuft.'),
        choice('server', 'Heimnetz-Server', null,
          'Dieser PC läuft dauerhaft und sammelt für das ganze Heimnetz.',
          [h('li', { class: 'setup-li setup-li--full' }, h('span', { class: 'setup-li__mark', 'aria-hidden': 'true' }, '✓'), h('span', null, 'Alles aus „Nur dieser PC“, ohne Einschränkung')),
            ...lists.serverOnly.map(f => li('plus', f))],
          'Windows fragt eventuell nach einer Firewall-Freigabe. Als Nächstes vergibst du ein Admin-Passwort.')),
    ];
  }

  // ---------- Schritt 2: UniFi ----------
  function field(key, label, { type = 'text', placeholder = '', help = '', autocomplete = 'off' } = {}) {
    const id = uid('setup-f');
    const input = h('input', { id, class: 'setup-input', type, placeholder, autocomplete, spellcheck: 'false', value: draft.unifi[key] ?? '',
      oninput: () => { draft.unifi[key] = input.value; } });
    return h('div', { class: 'setup-field' }, h('label', { for: id, class: 'setup-field__label' }, label), input, help ? h('span', { class: 'setup-field__help muted' }, help) : null);
  }

  function viewUnifi() {
    const out = h('p', { class: 'setup-test muted', 'aria-live': 'polite' });
    const testBtn = h('button', { type: 'button', class: 'btn', onclick: async () => {
      const payload = Object.fromEntries(Object.entries(draft.unifi).filter(([, v]) => v));
      if (!payload.unifi_controller_url) { out.textContent = 'Bitte zuerst die Controller-Adresse eintragen.'; return; }
      testBtn.disabled = true; out.className = 'setup-test muted'; out.textContent = 'Prüfe …';
      try {
        if (DEMO) throw new Error('Mit Beispieldaten wird nichts geprüft.');
        const r = await client.post('/api/v2/admin/test/unifi', payload, { timeout: 45000 });  // zwei Logins à 10 s
        out.className = `setup-test ${r.success ? 'setup-test--ok' : 'setup-test--error'}`;
        out.textContent = r.message || (r.success ? 'Verbindung klappt.' : 'Verbindung klappt nicht.');
      } catch (e) { out.className = 'setup-test setup-test--error'; out.textContent = e.message; }
      testBtn.disabled = false;
    } }, 'Verbindung testen');
    return [
      h('p', { class: 'setup__lead' }, 'Mit dem UniFi-Controller sieht NightmareCatcher WLAN-Werte, Switch-Ports, Geräte und Alarme. Ein Nur-Lese-Konto reicht. Du kannst das auch überspringen und später in den Einstellungen nachtragen.'),
      h('div', { class: 'setup-grid' },
        field('unifi_controller_url', 'Controller-Adresse', { type: 'url', placeholder: 'https://192.168.1.1', help: 'UniFi OS Konsole, z. B. UDM oder Cloud Key' }),
        field('unifi_site', 'Site', { placeholder: 'default' }),
        field('unifi_api_key', 'API-Key (empfohlen)', { type: 'password', autocomplete: 'new-password', help: 'UniFi Network → Einstellungen → Integrationen → API-Key' }),
        h('div'),
        field('unifi_username', 'Nutzername (Nur-Lese-Konto)', { autocomplete: 'off' }),
        field('unifi_password', 'Passwort', { type: 'password', autocomplete: 'new-password' })),
      h('div', { class: 'setup-testrow' }, testBtn, out),
    ];
  }

  // ---------- Schritt 3: Zugangsschutz (nur Heimnetz-Server) ----------
  function viewAccess() {
    const pw = (key, label, auto) => {
      const id = uid('setup-pw');
      const input = h('input', { id, class: 'setup-input', type: 'password', autocomplete: 'new-password', value: draft[key], 'data-autofocus': auto ? '' : null,
        oninput: () => { draft[key] = input.value; } });
      return h('div', { class: 'setup-field' }, h('label', { for: id, class: 'setup-field__label' }, label), input);
    };
    const set = caps && caps.access && caps.access.admin_password_set;
    return [
      h('p', { class: 'setup__lead' }, 'Als Heimnetz-Server ist NightmareCatcher von anderen Geräten erreichbar. Anschauen darf jeder im Heimnetz; Einstellungen ändern nur, wer das Admin-Passwort kennt. Hier am PC selbst brauchst du es nicht.'),
      set ? h('p', { class: 'setup-note' }, 'Es ist schon ein Admin-Passwort vergeben. Lass die Felder leer, um es zu behalten.') : null,
      h('div', { class: 'setup-grid' }, pw('password', 'Admin-Passwort (mind. 6 Zeichen)', true), pw('password2', 'Passwort wiederholen')),
      h('p', { class: 'setup-note muted' }, 'Weitere PCs koppelst du danach unter Einstellungen → Server-Modul mit einem Kopplungscode.'),
      !set ? h('p', { class: 'setup-note muted' }, 'Ohne Passwort lassen sich die Einstellungen nur an diesem PC ändern.') : null,
    ];
  }

  // ---------- Schritt 4: Fertig ----------
  function viewDone() {
    const u = draft.unifi.unifi_controller_url.trim();
    const rows = [
      ['Betriebsart', draft.stage === 'server' ? 'Heimnetz-Server' : 'Nur dieser PC'],
      ['UniFi', u ? u : 'später eintragen'],
    ];
    if (draft.stage === 'server') rows.push(['Admin-Passwort', draft.password ? 'wird gesetzt' : ((caps && caps.access && caps.access.admin_password_set) ? 'bleibt wie bisher' : 'keins (nur an diesem PC änderbar)')]);
    const mode = (id, title, text) => h('label', { class: ['setup-mode', draft.openMode === id && 'is-checked'] },
      h('input', { type: 'radio', name: 'setup-open', value: id, checked: draft.openMode === id, onchange: () => { draft.openMode = id; render(); } }),
      h('span', null, h('strong', null, title), h('span', { class: 'muted' }, ` · ${text}`)));
    return [
      h('p', { class: 'setup__lead' }, 'Fast geschafft. So wird NightmareCatcher eingerichtet:'),
      h('dl', { class: 'setup-summary' }, rows.flatMap(([k, v]) => [h('dt', null, k), h('dd', null, v)])),
      desktop ? h('fieldset', { class: 'setup-modes' }, h('legend', { class: 'setup-field__label' }, 'Oberfläche öffnen in'),
        mode('window', 'Eigenem Fenster', 'wie ein normales Programm'),
        mode('browser', 'Browser', 'als Tab im Standard-Browser')) : null,
      draft.stage === 'local'
        ? h('p', { class: 'setup-note muted' }, 'Einige Ansichten zeigen „Volle Funktion mit Server-Modul“. Sie funktionieren trotzdem, nur mit weniger Daten.')
        : h('p', { class: 'setup-note muted' }, 'Nach dem Abschließen öffnet sich der Server im Heimnetz. Das dauert ein paar Sekunden.'),
    ];
  }

  // ---------- Speichern ----------
  async function finish() {
    if (busy) return;
    if (DEMO) { close(false); return; }   // Beispieldaten (?demo=1): nichts speichern
    busy = true; render();
    try {
      // Der Stufenwechsel kommt zuletzt: Danach bindet der Server binnen Sekunden neu
      // (Verbindungen brechen kurz ab), alles andere ist dann schon gespeichert.
      const patch = {};
      if (desktop) patch.ui_open_mode = draft.openMode;
      for (const [k, v] of Object.entries(draft.unifi)) if (v && v.trim()) patch[k] = v.trim();
      if (Object.keys(patch).length) await client.put('/api/v2/admin/settings', patch);
      if (draft.stage === 'server' && draft.password) {
        const r = await client.put('/api/v2/admin/password', { password: draft.password });
        if (r && r.success === false) throw new Error(r.message);
      }
      await client.post('/api/v2/meta/setup', { completed: true, choice: draft.stage });
      const wantServer = draft.stage === 'server';
      if (!caps || caps.server_module_enabled !== wantServer) await client.put('/api/v2/admin/settings', { server_module_enabled: wantServer });
      busy = false;
      close(true, draft.stage);
    } catch (e) {
      busy = false; render();
      const errs = e.body && e.body.errors ? Object.values(e.body.errors).join(' ') : '';
      setMsg(`Speichern hat nicht geklappt: ${errs || e.message}`);
    }
  }

  async function skip() {
    if (DEMO) { close(false); return; }
    try { await client.post('/api/v2/meta/setup', { completed: true, choice: 'skipped' }); } catch { /* nächstes Mal wieder */ }
    close(true, 'skipped');
  }

  function close(done, choiceId = null) {
    overlay.remove();
    document.removeEventListener('keydown', onKey, true);
    document.body.classList.remove('has-setup');
    openInstance = null;
    refreshCapabilities();
    if (done && onDone) { try { onDone(choiceId); } catch (e) { console.error(e); } }
    if (prevFocus && prevFocus.focus) prevFocus.focus({ preventScroll: true });
    resolve({ done, choice: choiceId });
  }

  // Fokus im Dialog halten, Escape schließt (beim ersten Start = „Später einrichten“).
  function onKey(e) {
    if (e.key === 'Escape') { e.preventDefault(); if (firstRun) skip(); else close(false); return; }
    if (e.key !== 'Tab') return;
    const items = [...dialog.querySelectorAll('button:not([disabled]), input, [href]')].filter(x => x.offsetParent !== null);
    if (!items.length) return;
    const first = items[0]; const last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  document.body.append(overlay);
  document.body.classList.add('has-setup');
  document.addEventListener('keydown', onKey, true);
  render();
  openInstance = { promise };
  return promise;
}

/** Soll der Assistent von selbst erscheinen? Nur am PC selbst mit Sitzung, solange nicht erledigt. */
export function shouldAutoOpen(caps) {
  return !!(caps && caps.setup && caps.setup.completed === false && caps.access && caps.access.session);
}
