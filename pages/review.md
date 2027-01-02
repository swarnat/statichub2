# Visueller Review

Der visuelle Vergleich benötigt das [Standardprofil](setup.md#dienste-auswahlen) `review`. Ohne dieses Profil entstehen keine Review-Aufträge. Die manuelle Freigabe bleibt verfügbar. Bei einem Ausfall des aktivierten Workers bleibt die Prüfung wirksam.

Im Freigabemodus erzeugt jeder Upload einen Draft. Bevor er live geht, vergleicht StaticHub ihn mit dem aktuellen Live-Stand: Ein Browser rendert alle HTML-Seiten beider Revisionen, und das Portal zeigt die Unterschiede. Die Freigabe bleibt gesperrt, bis der Review vollständig ist.

Bei [Deployment-Templates](templates.md) sieht der Review nur die veröffentlichten Dateien. Ändert sich eine gemeinsame Kopfzeile, prüfe alle betroffenen URLs. Private Vorlagen und JSON-Dateien gehören nicht zum Seiteninventar.

## Ablauf

1. Der Upload eines Drafts reiht automatisch einen Review-Job ein (Vergleich: Draft gegen den aktuellen Live-Stand).
2. Der Review-Worker arbeitet Jobs nacheinander ab (ein Browser-Job gleichzeitig). Das Portal zeigt Status und Fortschritt unter **Visueller Review**.
3. Ein Mensch mit dem Recht „Freigeben“ trägt die **erwarteten Pfade** ein, also die Seiten, die sich ändern sollen.
4. Änderungen außerhalb dieser Liste gelten als **unerwartet**. Sie müssen ausdrücklich bestätigt werden. Die Bestätigung gilt nur für genau dieses Revisionspaar.
5. Danach kann der Draft freigegeben werden.

Der erste Release hat keinen Live-Stand zum Vergleichen: Alle Seiten erscheinen als „neu“, und es gibt keine unerwarteten Änderungen.

## Was verglichen wird

| Prüfung | Inhalt |
|---|---|
| Inventar | Alle HTML-Dateien beider Revisionen (`index.html` → `/`, `kontakt/index.html` → `/kontakt/`, `impressum.html` → `/impressum.html`) |
| Pixelvergleich | Vollseiten-Screenshots für Desktop (1280 × 800) und Mobil (390 × 844) |
| Strukturvergleich | Titel, sichtbarer Text, Links, Formularziele, Weiterleitungen |
| CSS-only | Sind HTML-Inhalt und Texte gleich, aber die Pixel verschieden, wird „nur CSS/Layout“ angezeigt |

Änderungsarten: **geändert**, **neu**, **entfernt**, **unverändert**, **fehlgeschlagen**, **Kollision**. Die Übersicht sortiert fehlgeschlagene, geänderte, neue und entfernte Seiten nach vorn und lässt sich nach Änderungsart und Gerät filtern. Die Detailansicht zeigt `Live | Draft | Differenz` sowie die Text-, Link- und Formularänderungen.

Seiten mit Weiterleitung (`<meta http-equiv="refresh" content="0; …">`) werden nicht fotografiert, sondern mit Ziel angezeigt. Dateien, die sich nur durch Groß-/Kleinschreibung unterscheiden, gelten als Kollision und sperren die Freigabe.

## Was die Freigabe sperrt

- Es gibt keinen Review für genau dieses Paar aus Draft und Live-Stand.
- Der Review läuft noch oder ist fehlgeschlagen.
- Der Review ist leer (keine Seite geprüft) oder unvollständig.
- Mindestens ein Screenshot ist fehlgeschlagen, oder eine Seite kollidiert.
- Unerwartete Änderungen sind nicht bestätigt.

Das Portal zeigt die Gründe an. „Erneut prüfen“ startet den Review neu und verwirft dabei die alten Ergebnisse und Bestätigungen.

## Worker-Betrieb

Compose startet `review-worker` und `browser`. Beide lesen die Releases schreibgeschützt. Der Browser kommuniziert nur über einen Unix-Socket und läuft mit Chromium-Sandbox. Das angepasste [Playwright-Seccomp-Profil](https://github.com/microsoft/playwright/blob/main/utils/docker/seccomp_profile.json) und vom Host erlaubte Benutzer-Namespaces sind erforderlich. Bei Startfehlern die Browser-Logs prüfen. Das gemeinsame StaticHub-Image enthält die Chromium Headless Shell und alle benötigten Schriftarten. Auf dem Server ist keine Browserinstallation erforderlich.

```bash
docker compose ps review-worker
docker compose logs --tail 100 review-worker
```

Hängengebliebene Jobs (Worker abgestürzt, Heartbeat älter als `STATICHUB_REVIEW_STALE_AFTER_SECONDS`) werden automatisch neu eingereiht. Stürzt der Worker dreimal hintereinander ab, ohne eine weitere Seite fertigzustellen, gilt der Job als fehlgeschlagen und der nächste ist an der Reihe. SIGTERM beendet den Worker nach dem laufenden Job.

### Vergleichsbilder und Wiederaufnahme

Neue Drafts werden für jede URL und beide Geräte frisch gerendert. Für die Live-Seite darf der Worker ein erfolgreiches Bild aus einem abgeschlossenen Review derselben Domain und Revision übernehmen. URL, Gerät, Renderprofil und SHA-256 des gespeicherten Bildes müssen stimmen. Das Profil berücksichtigt unter anderem Browser, Fonts im Docker-Image, Rendercode und Vergleichseinstellungen. Bei fehlenden oder beschädigten Bildern rendert der Worker die betroffene Ansicht erneut. Pro Job bleiben eigene Bilddateien erhalten. Bei zeitabhängigen Inhalten kann ein gespeichertes Live-Bild älter sein. Ein manueller Neustart erzeugt beide Seiten neu.

Nach einem Prozessabbruch übernimmt der nächste Versuch nur abgeschlossene Seiten mit vollständigen, geprüften Bildern und passendem Profil. Unvollständige Seiten werden für beide Geräte wiederholt. Jeder Versuch schreibt in ein eigenes Verzeichnis. Ein überholter Worker kann den neueren Versuch nicht abschließen. Beim ersten Neustart nach dem Upgrade fehlen alten Ergebnissen die Prüfsummen. Angefangene Reviews werden dann vollständig neu verarbeitet.

### Einstellungen

| Variable | Bedeutung |
|---|---|
| `STATICHUB_REVIEW_GATE` | Sperre aktiv (Standard: an). Nur für Tests abschalten. |
| `STATICHUB_REVIEW_CACHE_VERSION` | Bei zusätzlichen Änderungen der Renderumgebung den Wert erhöhen und den Review-Worker neu erstellen. Standard ist 1. |
| `STATICHUB_REVIEW_ROOT` | Speicherort der Screenshots |
| `STATICHUB_REVIEW_MAX_PAGES` | Maximale Seitenzahl je Review. Mehr Seiten lassen den Job fehlschlagen. |
| `STATICHUB_REVIEW_MIN_DIFF_PIXELS` | Ab so vielen abweichenden Pixeln gilt eine Seite als geändert |
| `STATICHUB_REVIEW_PIXEL_TOLERANCE` | Farbtoleranz je Kanal gegen Rauschen |
| `STATICHUB_REVIEW_PAGE_TIMEOUT_MS` | Zeitlimit je Seite |
| `STATICHUB_REVIEW_MAX_SHOT_HEIGHT` | Höhenlimit der Screenshots |
| `STATICHUB_REVIEW_ALLOWED_HOSTS` | Externe Hosts, die der Browser erreichen darf (Standard: keine) |

## Isolation und Reproduzierbarkeit

- Der Browser lädt beide Revisionen von einem internen Server auf `127.0.0.1`, jede unter `<revisions-uuid>.localhost`. Er erreicht weder Caddy noch Django, hat keine Admin-Sitzung und erzeugt keine Besucherstatistik.
- Im Produktionscontainer sind externe Hosts immer gesperrt. Die Allowlist gilt nur im lokalen Betrieb. Die Sperre gilt doppelt: per DNS-Regel des Browsers und per Request-Abfangung.
- Feste Umgebung: Locale `de-DE`, Zeitzone `Europe/Berlin`, reduzierte Bewegung, abgeschaltete Animationen, feste Viewports. Jede Aufnahme startet in einem frischen Browserkontext.
- Vor der Aufnahme lädt der Browser auch Bilder mit `loading="lazy"` und wartet, bis alle Bilder der Seite geladen sind. Dauert das länger als `STATICHUB_REVIEW_PAGE_TIMEOUT_MS`, gilt die Aufnahme als fehlgeschlagen. Der Fehlertext nennt ein betroffenes Bild.
- Screenshots sind nur für Mitglieder mit dem Recht „Freigeben“ der jeweiligen Domain abrufbar.

## Grenzen

- Interaktive Zustände (Menüs, Dialoge, Formularfolgen) werden nicht erfasst. Gezielte Browser-Szenarien sind als optionale Erweiterung vorgesehen.
- Dynamisch nachgeladene Inhalte von gesperrten externen Hosts fehlen in beiden Screenshots. Das ist gewollt, weil der Vergleich dadurch stabil bleibt.

## Gemeinsamer Browser für den KI-Editor

Der [KI-Editor](editor.md) nutzt denselben Browserdienst. Ausstehende Release-Prüfungen haben beim Start Vorrang. Beide Worker reservieren den Browser vor der Übernahme eines Auftrags über eine gemeinsame PostgreSQL-Sitzungssperre. Während eines laufenden Vergleichs bleibt der andere Auftrag in der Warteschlange. Die Wartezeit zählt nicht zum Browser-Zeitlimit. Bei [Template-Projekten](editor.md#template-projekte) rendert der Editor-Worker beide Stände vor dem Vergleich. Der Browser erhält den öffentlichen Git-Ausgangsstand und den privaten Vorschlag über einen Unix-Socket und entfernt die temporären Kopien nach dem Auftrag. Die Aufnahmen liegen beim privaten Vorschlag in PostgreSQL. Die Freigabe eines Deployments bleibt davon unabhängig.
