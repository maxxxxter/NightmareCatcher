// Gliederung der Einstellungen-Seite (P8).
// Die Felder kommen aus dem Settings-Schema; hier steht nur, welche Gruppe in welchem
// Abschnitt erscheint. Gruppen, die hier fehlen (neue Schlüssel späterer Pakete),
// landen automatisch im Abschnitt „Weitere“, damit nichts unsichtbar bleibt.

export const SECTIONS = [
  { id: 'allgemein', title: 'Allgemein', cards: ['general'] },
  { id: 'server', title: 'Server-Modul', cards: ['server', ':pairing', ':role'] },
  { id: 'unifi', title: 'UniFi', cards: ['unifi'] },
  { id: 'ueberwachung', title: 'Überwachung', cards: ['monitor'] },
  { id: 'messung', title: 'Messung und Schwellwerte', cards: ['local', 'agents', 'ping', 'watch', 'wifi', 'lan', 'gateway'] },
  { id: 'speedmonitor', title: 'Speed-Monitor', cards: ['bridge'] },
  { id: 'benachrichtigungen', title: 'Benachrichtigungen', cards: ['notify', 'mail', 'mqtt'] },
  { id: 'sicherheit', title: 'Sicherheit', cards: ['security', ':password'] },
  { id: 'etagen', title: 'Geräte und Etagen', cards: [':floors'] },
  { id: 'programm', title: 'Programm und Sicherung', cards: [':program', ':backup', ':loops'] },
];

/** Schlüssel, die in einer anderen Karte stehen als ihre Schema-Gruppe. */
export const PLACEMENT = {
  monitor_lan_throughput: 'lan',   // Schalter steht bei den Tacho-Schwellwerten (Konzept Abschnitt 10)
};

/** Untergruppen innerhalb einer Karte: Präfix → Titel. Der erste Schlüssel (…_enabled) blendet den Rest ein. */
export const SUBGROUPS = {
  notify: [
    { prefix: 'notify_ntfy_', title: 'ntfy', text: 'Push aufs Handy über die ntfy-App (ntfy.sh oder eigener Server).' },
    { prefix: 'notify_telegram_', title: 'Telegram', text: 'Nachricht über einen eigenen Telegram-Bot.' },
    { prefix: 'notify_gotify_', title: 'Gotify', text: 'Push über einen eigenen Gotify-Server.' },
    { prefix: 'notify_webhook_', title: 'Webhook', text: 'JSON an eine eigene Adresse, z. B. Home Assistant oder n8n.' },
  ],
};

export const CARD_TEXT = {
  general: 'Farbschema der Oberfläche und Grundverhalten der Auswertung.',
  unifi: 'Ein Nur-Lese-Konto reicht für WLAN-Werte, Ereignisse und Alarme. Der API-Key öffnet zusätzlich die neuere Integration API für Inventar und Gerätestatus.',
  monitor: 'Was der Server überwacht. Ausgeschaltete Bereiche erzeugen keine Ereignisse und keine Diagnosen.',
  local: 'NightmareCatcher misst diesen PC selbst mit, wie ein Agent: Ping, Jitter und Verlust zu Gateway und Internet, WLAN-Werte und bei Auffälligkeiten eine Traceroute. Ein separater Agent ist auf diesem PC nicht nötig.',
  agents: 'Grenzen für die Messungen der Agenten auf den PCs (Paketverlust, Jitter, WLAN-Signal).',
  ping: 'Der Server pingt selbst das Gateway und ein Ziel im Internet. So lässt sich unterscheiden, ob es drinnen oder draußen hakt.',
  watch: 'Einzelne Geräte oder Dienste im Heimnetz, die der Server ständig prüft.',
  wifi: 'Grenzen für WLAN-Zufriedenheit und Kanalauslastung je Access Point.',
  lan: 'Tachos für den internen Verkehr: Auslastung der Uplinks und Ports von Switches und Access Points.',
  gateway: 'Grenzen für CPU, Speicher und Temperatur des Gateways und für die eigene WAN-Grundabfrage.',
  bridge: 'Der Speed-Monitor kümmert sich um die Internetleitung. Mit der Brücke übernimmt NightmareCatcher dessen Werte für die Diagnose „drinnen oder draußen?“.',
  notify: 'Meldungen bei Störungen aufs Handy oder an andere Dienste.',
  mail: 'Regelmäßige Berichte und Sofort-Alarme per E-Mail.',
  mqtt: 'Werte an einen MQTT-Broker senden, auf Wunsch mit automatischer Erkennung in Home Assistant.',
  security: 'Schützt den Empfang von Messwerten vor fremden Absendern.',
};
