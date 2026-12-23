// Seite „Störungen“. Gerüst aus B2, Inhalt baut Paket P6 (Störungsfälle, Zeitachse, Ereignisliste).
import { placeholderPage } from '../../core/page.js';

export default placeholderPage({
  title: 'Störungen',
  subtitle: 'Störungsfälle mit Ursache und Belegen',
  paket: 'P6',
  text: 'Zusammengehörige Ereignisse werden hier zu Störungsfällen gebündelt, mit Zeitachse, vermuteter Ursache und Traceroute-Ergebnissen.',
  links: [{ label: 'Ereignisse in der bisherigen Übersicht', href: '/static/legacy.html' }],
});
