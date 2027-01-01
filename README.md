# Website von StaticHub

Dieser Branch enthält nur die Projekt-Website und hat keine gemeinsame Historie mit `main`. Bitte nicht zusammenführen.

- `public/` ist der fertige Webroot aus HTML, CSS und einem kleinen Skript für die Lightbox, ohne Build-Schritt.
- `public/img/` enthält Aufnahmen einer Testinstanz mit Beispieldaten (1920 × 1080).
- `.github/workflows/statichub.yml` lädt `public/` bei jedem Push auf `website` zu `https://api.statichub.de` hoch.

Das Deploy-Token der Zieldomain liegt als Actions-Secret `STATICHUB_TOKEN` im Repository oder in der Umgebung `website`.

Nach Änderungen an `style.css`, `lightbox.js`, `mark.svg` oder einem Bild den Wert hinter `?v=` in `index.html` ändern, sonst zeigen Browser den alten Stand aus dem Cache.

Lokal ansehen: `python3 -m http.server -d public 8090`

Schrift: Atkinson Hyperlegible Next, SIL Open Font License, siehe `public/fonts/LICENSE.txt`.
