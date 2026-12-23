# Beispieldaten für den Demo-Modus

Mit `?demo=1` in der Adresse (z. B. `http://localhost:8765/?demo=1#/overview`) beantwortet
`api.get()` Anfragen aus diesen Dateien, sofern die Seite sie angemeldet hat
(`fixtures: '<name>'` im Seitenmodul oder `registerFixtures('<name>')`).

- Je Paket eine eigene Datei: `overview.json` (P6), `incidents.json` (P6), `devices.json` (P7) …
- Format: Pfad ohne Query → Antwort, z. B. `{ "/api/v2/overview": { … } }`.
- Ohne `?demo=1` werden die Dateien nie geladen.
