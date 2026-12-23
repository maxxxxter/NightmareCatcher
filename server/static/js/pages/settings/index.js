// Seite „Einstellungen“. Gerüst aus B2, Inhalt baut Paket P8. Bis dahin gilt die alte Seite /settings.
import { placeholderPage } from '../../core/page.js';

export default placeholderPage({
  title: 'Einstellungen',
  subtitle: 'Grundeinstellungen, UniFi, Benachrichtigungen, Darstellung',
  paket: 'P8',
  text: 'Die neuen Einstellungen kommen mit Paket P8. Bis dahin funktionieren alle Einstellungen auf der bisherigen Seite. Das Farbschema wählst du schon jetzt über das Menü oben links.',
  links: [{ label: 'Bisherige Einstellungen öffnen', href: '/settings' }],
});
