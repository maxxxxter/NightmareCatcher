// Seite „Übersicht“. Gerüst aus B2, Inhalt baut Paket P6 (Diagnose-Karte, Ampeln, Störungen, Etagen).
// Vertrag: siehe js/app.js. Komponenten: /static/js/components/index.js, Beispiele: /static/dev/gallery.html
import { placeholderPage } from '../../core/page.js';

export default placeholderPage({
  title: 'Übersicht',
  subtitle: 'Was gerade im Heimnetz los ist',
  paket: 'P6',
  text: 'Hier steht künftig in einem Satz, ob alles in Ordnung ist oder wo die Ursache eines Rucklers liegt, darunter die Belege. Bis dahin zeigt die bisherige Übersicht alle Messwerte.',
  links: [{ label: 'Bisherige Übersicht öffnen', href: '/static/legacy.html' }],
});
