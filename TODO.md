# TODO – StaticHub

Abgeleitet aus `CONCEPT.md`. Etappen 1–5 entsprechen dem Arbeitsauftrag dort, Etappe 0 und die Querschnittsthemen kommen aus den Qualitätszielen.

Qualitätsvorgaben für jede Etappe:
- Jede Aufgabe kommt mit Tests. Die Gesamt-Coverage (Branch) bleibt über 80 %.
- Jede Etappe ergänzt die Admin-Doku in `pages/`.
- Alle automatisierten Prüfungen aus Etappe 0 sind grün, bevor eine Etappe als erledigt gilt.

## Slim und optionale Dienste

- [x] Tag `slim` im selben Repository und eigenständige Compose-Vorlage für PostgreSQL, Caddy und Django mit Hintergrundarbeit.
- [x] Standarddienste per Profil kombinieren, Portal und serverseitige Prüfungen an die Auswahl binden.
- [x] Isolierten Docker-Upload, Rechte und manuelle Freigabe testen. Installation und Wechsel dokumentieren.
- [ ] Optional die drei KI-Livetests mit konfiguriertem Testmodell und Endpunkt wiederholen. Lokal fehlte die Testkonfiguration.

## Skill für KI-Harnesse

- [x] `skills/statichub/SKILL.md` mit Möglichkeiten, Einbindung einer Website, Konfiguration und Links zur Doku. Tests vergleichen Verweise und Beispiele mit Doku und Code.
- [ ] Praktische Abnahme mit einer neuen Website auf einer Testdomain.

## Etappe 0 – Fundament und Qualitätsautomatisierung

### Repository und Projekt
- [x] Git-Repository anlegen, `.gitignore`, `README.md`, Lizenz
- [x] GitHub-Repository unter `swarnat/statichub2` anlegen und als Remote setzen (Profil `swarnat`)
- [x] `pyproject.toml` mit Abhängigkeiten über `uv`, Lockfile einchecken
- [x] Django-Projekt mit getrennten Settings für Entwicklung, Test und Produktion
- [x] Konfiguration und Zugangsdaten ausschließlich aus der Laufzeitumgebung
- [x] Lokales PostgreSQL per Docker Compose, dazu lokale Testdienste für SMTP und HTTP-API
- [x] Dev Container für VS Code mit PostgreSQL und Mailpit, Start und Stop mit dem VS-Code-Fenster
- [x] Eigene Datenbankrolle für Django dokumentieren

### Lint, Typen, Security
- [x] Ruff für Lint und Format, breiter Regelsatz inklusive Bandit-Regeln (`S`)
- [x] mypy im strict-Modus mit django-stubs
- [x] bandit und pip-audit
- [x] Secret-Scan mit gitleaks
- [x] `manage.py check --deploy` und `makemigrations --check`
- [x] djlint für Templates
- [x] Caddyfile validieren (`caddy validate`)
- [x] Betriebsart prüfen (Docker-Compose-Stack lokal gestartet, Deployment, Caddy-Reload, Chromium, Backup und Restore durchgespielt; ersetzt die frühere systemd-Prüfung)
- [x] YAML-Lint, shellcheck, hadolint, soweit Dateien vorhanden
- [x] pre-commit führt dieselben Prüfungen lokal aus
- [x] Dependabot oder Renovate einrichten
- [x] SonarQube anbinden: Projekt anlegen, `sonar-project.properties` mit Projektschlüssel, Quellen, Tests und Coverage-Pfad (`coverage.xml`)
- [x] SonarQube-Analyse als CI-Schritt nach den Tests, ohne gespeichertes Token (Secretless-Analyse per GitHub-OIDC, in SonarQube Cloud aktiviert)
- [x] Quality Gate „Sonar way“ ist zugewiesen und im CI-Job `quality` als Prüfschritt eingebunden, Coverage auf neuem Code mindestens 80 % (Stand: 98,3 %)
- [x] Branch-Protection auf `main` verlangt die Checks `quality` und `docker`, damit das Gate Merges wirklich blockiert (Ruleset `default` aktiv, `required_status_checks` per API geprüft)
- [x] Offene Sonar-Issues und Security Hotspots vor Etappenabschluss abarbeiten (Stand: 40 Funde behoben oder begründet ausgenommen, 0 offene Issues, 0 Hotspots)

### Tests und Coverage
- [x] pytest, pytest-django, pytest-cov mit Branch-Coverage
- [x] `fail_under = 80` in der Konfiguration
- [x] Tests laufen immer gegen PostgreSQL
- [x] Marker für langsame Playwright-Tests, Coverage dafür getrennt ausweisen
- [x] Coverage-Report als CI-Artefakt
- [x] Optional: Mutation-Testing (mutmut) für Rechte und Archiv-Upload (194 von 199 Mutanten erkannt, Rest gleichwertig, siehe `pages/qualitaet.md`). Die Freigabelogik ist nicht einbezogen.

### CI und Doku-Gerüst
- [x] GitHub Actions mit PostgreSQL-Service: Lint, Typen, Security, Tests, Doku-Build
- [x] `mkdocs.yml` mit Material-Theme, Quellen in `pages/`
- [x] `mkdocs build --strict` und Linkprüfung in der CI
- [x] Workflow veröffentlicht bei Push auf `main` nach GitHub Pages
- [x] Doku-Startseite und Architekturüberblick (Admin-Zielgruppe, Deutsch)

## Etappe 1 – Release-Verwaltung

### Modelle und Rechte
- [x] Domainmodell: normalisierter Hostname, Direkt-/Freigabemodus, Live-Stand, feste Draft-Domain, LogLynx-Schalter
- [x] Reservierte Hosts für Admin, API und Preview sperren
- [x] Rechte pro Domain (Release-Prüfung und Freigabe, Statistik, Funktionskonfiguration), serverseitig am konkreten Objekt geprüft
- [x] Benutzerportal (HTMX), das auch ohne Django-Admin-Zugang funktioniert: Domains, Revisionen mit Rollback, Tokens, Mitglieder, Einstellungen
- [x] Deploy-Tokens: pro Domain, nur Upload, zufällig erzeugt, einmalig angezeigt, gehasht gespeichert
- [x] Token-Widerruf und Rotation

### Upload und Revisionen
- [x] Upload-API mit Token-Authentifizierung
- [x] Archivprüfung: Typ, Datei- und Größengrenzen, nur reguläre Dateien und Verzeichnisse
- [x] Schutz vor Pfad-Traversal, Symlinks und Archivbomben
- [x] Entpacken in privaten Staging-Bereich, erst nach Validierung in den Release-Speicher
- [x] Unveränderliche Revision mit Domain, Artefakt-Hash, Git-Commit, Pipeline-Referenz, Zeit und Funktionskonfigurationsstand
- [x] Idempotenzkennung: gleicher Upload liefert dieselbe Revision, andere Daten mit gleicher Kennung sind ein Konflikt
- [x] Release-Speicher je Domain unter `domains/<uuid>/`, UUIDs statt Hostnamen als Ordnernamen
- [x] Interne Deduplizierung identischer Daten, jede Referenz bleibt wiederherstellbar
- [x] Keine automatische Löschung von Revisionen
- [x] Speicherüberwachung, bei Platzmangel Ablehnung mit verständlicher Fehlermeldung

### Live-Schaltung und Rollback
- [x] Direktmodus: nach technischen Prüfungen atomar live schalten
- [x] Release-Zeiger als maßgeblicher Live-Stand
- [x] Serialisierung von Upload-Veröffentlichung, Freigabe und Rollback pro Domain
- [x] Idempotente Wiederherstellung der Metadaten nach Abbruch zwischen Dateisystemwechsel und DB-Update
- [x] Rollback auf vorhandene Revision ohne Neubau, mit Audit-Eintrag
- [x] Audit-Log

### Beispiele und Auslieferung
- [x] Kleine statische Beispielwebsite
- [x] Zweites Beispiel mit anderem Generator und anderem Ausgabeordner
- [x] Minimalen curl-Upload und Deploy-Client mit Vor- und Nachteilen für CI, Prüfsumme und Token-Schutz vergleichen
- [x] CI/CD-Anleitung mit gemeinsamem BusyBox-Skript, Statusprüfung und Beispielen für 19 Plattformen
- [x] Separates Alpine-Deploy-Image mit versionierter Veröffentlichung und Tests beider Varianten
- [ ] Nach dem Merge den Docker-Hub-Tag deploy-1 prüfen und mit einer Testdomain abnehmen (lokal kein Docker oder Live-LogLynx)
- [x] Kopierbare GitLab-CI-Konfiguration mit frei wählbarem Ausgabeordner
- [x] Baustellenseite mit Illustration auf registrierten Produktionsdomains bis zur ersten Live-Schaltung
- [x] Caddy-Grundkonfiguration: statische Auslieferung nach registriertem Hostnamen
- [x] Interner Freigabe-Endpunkt für On-Demand-TLS
- [x] On-Demand-TLS im Container-Betrieb: Upstream-Host erlaubt, keine HTTPS-Weiterleitung für `/internal/tls/ask`

### Abnahme Etappe 1
- [x] Zwei Repositories mit unterschiedlichen Artefakten deployen unabhängig auf denselben Caddy
- [x] Token von Domain A kann nichts für Domain B hochladen
- [x] Unvollständiges oder ungültiges Archiv verändert keinen aktiven Stand
- [x] Doku: Domains, Rollen, Tokens, Deployment und CI-Beispiel

## Etappe 2 – Freigabe und Preview

- [x] Freigabemodus: validierter Stand wird aktiver Draft
- [x] Genau eine feste, zufällig benannte Draft-Subdomain pro Deployment-Ziel
- [x] Höchstens ein aktiver Draft, neuer Draft ersetzt den alten nur als Zeiger
- [x] Ersetzte und verworfene Drafts bleiben in der Historie
- [x] Hinweisseite der Draft-Domain, wenn kein Draft vorliegt
- [x] Zugriffsschutz der Vorschau: Login oder befristeter, widerrufbarer Freigabelink
- [x] Freigabelinks an die konkrete Revision gebunden, ungültig beim Wechsel
- [x] Keine Admin-Sitzungen und keine Produktions-Secrets in der Preview
- [x] Wildcard-DNS und Zertifikat für Preview-Hosts dokumentieren
- [x] Freigabe nennt explizit Draft und Vergleichsbasis
- [x] Neuer Review nötig, wenn sich Draft, Live-Stand oder geprüfte Konfiguration geändert hat
- [x] Veraltete Freigabe scheitert sauber
- [x] Verwerfen eines Drafts
- [x] Tests für konkurrierende und wiederholte Uploads
- [x] Prüfung, dass interne Links und Assets innerhalb der Revision bleiben
- [x] Sichtbarmachen von Canonical-URLs, absoluten Produktionslinks und externen Abhängigkeiten

### Abnahme Etappe 2
- [x] Draft erscheint unter fester Draft-Domain, zweiter Upload ersetzt ihn unter gleicher Adresse
- [x] Vorheriger Draft bleibt in der Historie
- [x] Nach Freigabe zeigt die Draft-Domain den Hinweis auf fehlenden Draft
- [x] Doku: Freigabemodus und Preview
- [x] WebP-Bilder und Webschriften in Vorschau und Review auch ohne `/etc/mime.types` im Docker-Image mit dem richtigen MIME-Typ ausliefern.

## Etappe 3 – Visueller Review

### Inventar und Rendering
- [x] URL-Inventar aus allen HTML-Dateien beider Revisionen (`index.html` → `/`, `kontakt/index.html` → `/kontakt/`, `impressum.html` → `/impressum.html`)
- [x] Redirects und Kollisionen explizit behandeln
- [x] Review-Jobs mit persistentem Status und Fortschritt, außerhalb des HTTP-Requests
- [x] Playwright-Worker als dauerhafter Dienst, zunächst ein Browser-Job gleichzeitig
- [x] Beide Revisionen per ID an den internen Review-Zugriff binden
- [x] Reproduzierbare Umgebung: Browser-Version, Viewport, Fonts, Locale, Zeitzone
- [x] Animationen und Ladeverhalten stabilisieren
- [x] Desktop- und Mobil-Screenshots in voller Seitenhöhe
- [x] Browser isoliert von Admin, Secrets und internen Diensten, erlaubte externe Ressourcen explizit festlegen
- [x] Interner Review-Host, damit Aufrufe keine Besucherstatistik erzeugen
- [x] Erneuter Prüflauf, idempotente Wiederholung

### Vergleich und Oberfläche
- [x] Pixelvergleich
- [x] Strukturvergleich: Titel, sichtbarer Text, Links, Formularziele
- [x] CSS-only-Änderungen fallen auf
- [x] Ansicht `Live | Draft | Differenz` mit Text- und Linkänderungen
- [x] Sortierung: geändert, neu, entfernt, fehlgeschlagen zuerst
- [x] Filter nach Änderungsart und Gerät
- [x] Leere, unvollständige oder fehlgeschlagene Prüfung sperrt die Freigabe
- [x] Erster Release ohne Live-Stand: alle Seiten als neu
- [x] Erwartete URL-Pfade pro Review durch berechtigten Menschen hinterlegen
- [x] Änderungen außerhalb der Liste als unerwartet markieren und explizit bestätigen, Bestätigung gilt nur für das Revisionspaar
- [x] Optional: gezielte Browser-Szenarien für interaktive Zustände (`tests/portal/test_browser_scenarios.py`: Login, HTMX-Tabwechsel ohne Neuladen, Zurück/Vor, Mitglied hinzufügen mit aria-live, Bestätigungsdialog, Tastaturfokus, keine CSP-Verletzung)

### Abnahme Etappe 3
- [x] Erwartete Änderung an `/kontakt/` zeigt zusätzliche globale Änderungen als unerwartet
- [x] Absichtlich geänderte globale Navigation lässt zusätzliche Seiten erscheinen
- [x] Neue und entfernte Seiten, CSS-only-Änderungen, geänderte Linkziele und fehlgeschlagene Screenshots sichtbar
- [x] Doku: Review-Workflow und Worker-Betrieb

- [x] Identische Canonical- und Open-Graph-Ziele pro Seite auch in alten Berichten zusammenfassen.

## Etappe 4 – Dynamische Funktionen

- [x] Verschlüsselte SMTP-Provider je Domain mit Profilzuordnung, TLS und Anmeldung im Worker.
- [x] Typabhängiger Assistent mit automatisch vergebenen UUID-Pfaden und Bearbeitung bestehender Endpunkte.

- [x] Versionierte Registry mit stabilen Namen
- [x] Funktionstyp: Kennung mit Version, Konfigurations-, Eingabeschema, Ausgabeformat, Ausführungsmodi, Preview-Verhalten
- [x] Endpunktmodell: Domain, Methode, Pfad unter `/api/`, Funktionstyp, Ziel, Zugriffsregel
- [x] Ausführungskontext mit Domain, Release-ID, Umgebung, Ausführungs-ID, Identität und erlaubten Secret-Referenzen
- [x] Gemeinsame Prüfung: Schema, Zugriff, Request-Größe, Rate-Limit, Timeout, HTTP-Fehler, Audit, Logs
- [x] Hintergrundjobs mit persistentem Zustand, Idempotenz und Wiederholungsregeln
- [x] Unterschiedliche Zustände für eindeutigen Fehler und unklaren Ausgang
- [x] Kurze Datenbanktransaktionen
- [x] Secrets pro Domain und Umgebung verschlüsselt, Schlüssel getrennt von DB und Repo
- [x] Klare Fehler bei fehlenden, fehlerhaften oder deaktivierten Secret-Referenzen, ohne Wertausgabe
- [x] Funktionskonfiguration ohne Upload mit denselben Dateien als neue Live-Revision oder neuen Entwurf übernehmen
- [x] Konfigurationsstand wird pro Revision gespeichert, ältere Revisionen behalten ihren Stand
- [x] Rollback meldet fehlende Laufzeitvoraussetzungen klar
- [x] Optionale `routes.yaml`: Import validiert und autorisiert, CI-Identität darf nichts davon ändern
- [x] Caddy leitet dynamische Endpunkte per Reverse Proxy weiter, Release-ID aus derselben Quelle wie statische Dateien
- [x] Preview-Modi: feste Antwort, Simulation, freigegebener Testdienst, keine schreibenden Produktionsaktionen
- [x] `send_mail.v1`: HTML-Formular und JSON, Absender und Empfänger aus Zustellprofil, validiertes Reply-To, keine blinde Wiederholung bei unklarem SMTP-Ausgang
- [x] `http_read.v1`: freigegebenes Ziel, feste Parameter, optionales Token aus Secret-Speicher, Begrenzung für Netz, Redirects, Timeout und Antwortgröße, nur vereinbarte Felder zurückgeben
- [x] SSRF-Schutz und Tests dafür

### Abnahme Etappe 4
- [x] Vorschau-Formulartest versendet keine Produktionsmail
- [x] Rechte-, Fehler- und Rollback-Verhalten getestet
- [x] Rollback stellt Dateien und passende Endpunktkonfiguration wieder her
- [x] Doku: Funktionen, Secrets, Zustellprofile

## Etappe 5 – LogLynx und Betrieb

- [x] LogLynx-Toggle pro Domain, neue Domains starten deaktiviert
- [x] Caddy schreibt JSON-Access-Log nur für aktivierte Domains, Preview-, Review- und Admin-Hosts bleiben draußen
- [x] Validierte Caddy-Konfiguration bei Änderung der Liste, normales Deployment braucht keinen Reload
- [x] LogLynx-Dienst liest das gemeinsame Log (lokal mit dem Image `k0lin/loglynx` und echtem Caddy geprüft: Import, Hostfilter, Redaktion. Unit auf der Ziel-VM noch abzunehmen)
- [x] Aufbewahrung der Statistik dokumentieren, unabhängig von der Revisionsaufbewahrung (`DB_RETENTION_DAYS`, geprüft im LogLynx-Binary)
- [x] Interner HTTP-Client für `stats/summary`, `stats/timeline`, `stats/top/paths`
- [x] Serverseitig gesetzte Filter für Dienst und Typ, keine freien Hosts, Pfade oder Hostfilter aus dem Browser
- [x] Statistikansicht pro Domain mit Rechteprüfung vor jeder Abfrage
- [x] Statistik: Säulendiagramm der Anfragen (SVG ohne JavaScript), Seiten und Dateien getrennt
- [x] Statistik: Seiten und Dateien nur mit Status 200, Listen für 404- und Serverfehler (LogLynx-Fork mit Statusfilter, Rückfall ohne Filter)
- [x] Cache berücksichtigt Domain und Zeitraum und umgeht keine Rechteprüfung
- [x] Portal bleibt nutzbar, wenn die Statistik nicht erreichbar ist
- [x] Statistikadapter nutzt Domainrechte, allgemeine Funktionskonfiguration hat keinen LogLynx-Zugang
- [x] Beispielkonfigurationen für Caddy und Betrieb (Django, Worker, LogLynx). Ersetzt: Betrieb nur noch in Docker (`Dockerfile`, `deploy/compose.yaml`)
- [x] Restart-Anleitung
- [x] Backup und Restore von PostgreSQL, Release-Dateien und Anwendungsschlüssel
- [x] Restore zusammenhängend prüfen: Release-Zeiger zeigen auf vorhandene Artefakte, Secrets lassen sich entschlüsseln

### Abnahme Etappe 5
- [x] Nur Domains mit aktiver Erfassung erscheinen mit neuem Traffic
- [x] Preview- und Screenshot-Zugriffe verfälschen die Zahlen nicht
- [x] Benutzer von Domain A erhalten auch beim direkten Aufruf der Statistik-URL von B keine Daten
- [x] Doku: Statistik, Backup/Restore, Betrieb und Troubleshooting

## Abschluss

- [x] Alle Abnahmekriterien aus `CONCEPT.md` abgehakt
- [x] Migrationen und Integrationstests laufen gegen PostgreSQL
- [x] Gesamt-Coverage über 80 %, CI grün, SonarQube Quality Gate bestanden (Coverage 98,6 %, CI-Lauf auf `main` grün, Gate `OK`)
- [x] Admin-Doku vollständig, Pages-Veröffentlichung geprüft (https://swarnat.github.io/statichub2/ liefert 200, die Seite `statistik` enthält den aktuellen Stand, `mkdocs build --strict` in CI grün)
- [x] Lokales Setup, Backup und Restore dokumentiert
- [x] Abschlussbericht mit Testergebnissen, Annahmen und offenen Punkten (in der letzten Antwort der Umsetzung)
- [x] Setup mit fertigem Docker-Image und zwei Dateien, DNS und alle Werte der Produktionsvorlage erklärt
- [x] Produktionsimage ohne uv-Cache und zweiten Chromium-Browser bauen, Screenshots im Image prüfen

## Nacharbeit zu Deployment und Review

- [x] Freigabehistorie für Rollbacks in Portal und Kommandozeile erzwingen
- [x] Uploads getrennt annehmen und über persistente Jobs ausführen
- [x] Browser über Unix-Socket vom Review-Worker trennen und Berechtigungen begrenzen
- [ ] Docker-Abnahme des isolierten Browsers und der aktualisierten Compose-Datei auf der Ziel-VM

## Optionale Wildcard-Zertifikate für Vorschauen

- [x] On-Demand als Standard erhalten und DNS-01 über einen optionalen Compose-Startdienst anbieten
- [x] Provider-Modul für Django-Validierung und Caddy aus demselben Volume lesen
- [x] DNS-Token nur für Caddy bereitstellen, dns_persist bis zur Unterstützung ausdrücklich ablehnen
- [x] IONOS, DigitalOcean, deSEC, DuckDNS, Netcup, INWX, RFC 2136 und ACME-DNS mit eigener CI-Prüfung ergänzen
- [ ] Echte DNS-01-Ausstellung und Erneuerung auf der Ziel-VM abnehmen (lokal kein Docker oder Live-LogLynx)

## Domainbezogener Speicher und Review-Laufzeit

- [x] Unveränderte Vergleichsbilder nach Prüfung wiederverwenden
- [x] Abgebrochene Reviews seitenweise fortsetzen und veraltete Versuche abweisen
- [x] Datei- und Artefaktdeduplizierung pro Domain mit Altbestandsübernahme und Restore-Prüfung

## Vorschauzugang und Domain-Konfiguration

- [x] Plattform-Hosts aus einer Basisdomain ableiten, explizite Einstellungen weiter unterstützen
- [x] HTTP Basic Auth für den aktiven Draft und befristete Gastzugänge auf derselben Adresse
- [x] Festes Vorschaupasswort je Domain, Gastzugänge für alle Drafts und auf Wunsch unbefristet
- [x] Vorschaupasswort im Portal erneuern, ohne Gastzugänge zu sperren
- [ ] Praktische Abnahme der domainweiten Zugänge über mehrere Drafts
- [x] Systemanforderungen tabellarisch darstellen und optionale Hostnamen und Variablen nach den Pflichtangaben kennzeichnen

## KI-Website-Editor

Details und Abnahmekriterien stehen im [Editorkonzept](docs/AI-Editor.md).

- [x] Konzept für Bearbeitung, Medien, Isolation und Git-Übernahme festhalten
- [x] Domainrechte und englische Promptversionen im Django-Admin
- [x] Repository- und Inferenzprofile mit verschlüsselten Zugangsdaten
- [x] GitHub und GitLab lesend anbinden, Ausgangscommit fixieren, Dateibaum und Blob-IDs prüfen
- [x] Asynchrone Git-Leseprüfung im Admin und privater Auftragsentwurf mit Seitenauswahl im Portal
- [x] Auftragsverwaltung, isolierter Runner und Hintergrundverarbeitung
- [x] Dateiwerkzeuge mit Bearbeitungsgrenzen und Hashprüfung
- [x] Text-Inferenz, Dialog und kontrollierte Werkzeugaufrufe
- [x] Private Bild- und PDF-Uploads mit Prüfung, Vorschau, Beschreibung und Medienpfaden
- [x] Bild-API, explizite Bildanfrage im Portal, Worker-Werkzeug und Kontingente
- [x] Automatische Bildanforderung durch den Text-Harness anbinden
- [x] Portal um KI-Dialog und Vergleich ergänzen
- [x] Gemeinsame Playwright-Prüfung mit isolierten Editor-Arbeitsständen
- [x] Git-Übernahme aus dem Portal und Deployment-Zuordnung
- [x] Betriebsanleitung und Integrationstests mit simulierten APIs und lokalem Chromium
- [ ] Praktische Abnahme mit Testrepositorys, Inferenzdiensten und Deployment-CI in Docker
- [x] Weitere Uploads und Browserbefunde bei Folgeaufträgen im Dialog
- [ ] Automatische Korrekturrunden bei Browserfehlern
- [ ] Abgleich nach unterbrochener PR/MR-Erstellung automatisieren. Bis dahin Git-Stand manuell prüfen.
- [x] CVE-2026-137940 ausschließlich für Pillow 13.0.0 ausnehmen und tägliche uv-Updates einrichten
- [ ] Nach dem ersten korrigierten Pillow-Update die inaktive Ausnahme aus dem Audit entfernen.
- [x] PR #25 · Relative Links je Dokumentbasis prüfen und Hinweise aus der ersten Analyse bearbeiten.
- [x] PR #25 · Schreibgeschützte Website-Dateien im Browservergleich berücksichtigen und HTML-Parser vereinfachen.
- [x] KI-Editor mit einem lokalen OpenAI-kompatiblen Modell auf synthetischer Website prüfen
- [x] Gebündelte Aufrufe, atomare Bearbeitung mehrerer Dateien und kurze Zusammenfassungen
- [x] Optionalen Modelltest für einen globalen Footer mit Playwright einrichten
- [x] PR #25 · Browser für Editor und Release vor Jobübernahme gemeinsam reservieren.
- [x] Öffentliche Git-APIs automatisch auswählen und Repository-Zugänge im Admin gruppieren

## Sichere Templates beim Deployment

- [x] Manifest v1 mit statischen Includes, JSON-Daten, kontextabhängigem Escaping und Grenzen im Go-Renderer.
- [x] Linux-Netzwerksperre, isolierte Prozessumgebung, versionierter Build und lokale Prüfung mit `make verify-renderer`.
- [x] Private Originalarchive, geprüfte Warteschlange und getrenntes Artefakt für Preview, Review, Live, Wiederherstellung und Rollback.
- [x] Getestetes Beispiel und [Anleitung mit KI-Vertrag](pages/templates.md).
- [ ] Docker-Abnahme mit Image-Build, Caddy-Validierung und DNS-Modulen in CI nachholen. Lokal fehlt der Docker-Socket, User-Namespaces sind gesperrt. Der Docker-Test für das erzeugte Caddyfile bleibt deshalb rot.
- [ ] Praktische Abnahme auf einer Testdomain und nach Veröffentlichung CI, Reviews und Sonar prüfen.
- [x] Git-Inventar, geschützte JSON-Quellen, Medienpfade und gerenderter Editorvergleich beider Stände mit gemeinsamem Header.
- [x] Renderer-Fingerprint und Kontext-Hashes, Replay nach Upgrade, beschädigte Originale und unveränderte Live- und Draft-Zeiger testen.
- [x] Original, Eingabebaum, Kontext und Ausgabe bei Restore und Speicherübernahme ohne erneutes Rendering prüfen.
- [x] Sonar-Nacharbeit: Git-Quellenauswahl, Include-Verarbeitung und einzelne Seitenausgabe ausgelagert, Pfadpräfixe vereinheitlicht und vier Fehlertests auf den geprüften Aufruf begrenzt.

## KI-Editor für Quellprojekte

- [x] Projektprofile, erweiterte Dateitypen und explizite KI-Analyse mit englischem Projekt-Memory, manuellen Hinweisen und Aktualisierung bei Strukturänderungen.
- [x] Isolierter Hugo-Build für Seitenliste und Playwright, URL-Zuordnung, Markdown, statische Medien und begrenzte Korrektur bei fehlerhaftem Vorschlag.
- [x] Docker-Test ohne Netzwerk und synthetisches Hugo-Projekt mit Chromium und simulierten API-Antworten.
- [x] Hugo-Test mit echtem Textmodell nach Wiederherstellung des KI-Servers erfolgreich wiederholen.
- [x] Projektanalyse mit AGENTS.md und README.md starten und weitere Quellen über begrenzte Lesewerkzeuge erkunden. Erkennung eines eigenen Generators mit Qwen getestet.
- [x] Hugo-Themes als Git-Submodul am festgehaltenen Commit laden. Token nur für den eigenen Git-Server, Archivinhalt gegen Objekt-IDs geprüft.
- [x] Hugo-Zeitlimit auf 120 Sekunden erhöhen, Ursachen einzeln melden und Hugo-Ausgabe im Docker-Log zeigen.
- [x] Abgefangene Fehler aller Dienste und Serverfehler des Portals ins Docker-Log schreiben.
- [x] Uploads im Editor asynchron übertragen, Formularfelder nach Bearbeitungsbereich zeigen, Start und Speichern klar trennen.
- [x] Während eines Medien-Uploads geänderte Beschreibungen beim Austausch des HTMX-Fragments erhalten. 37 Upload-Tests inklusive Browser-Regressionen lokal grün.
- [x] Vollständige Prüfsuite zum Upload-Fix in CI bestätigt (1.006 Tests).
- [x] JavaScript-Coverage des Upload-Fixes aus dem echten Chromium-Test erheben und als LCOV-Bericht in Sonar einlesen.
- [x] Browser-Coverage für den Bildvergleich mit Slider, Nebeneinander- und Differenzansicht über dieselbe LCOV-Pipeline wie Uploads erfassen (keine getrennten Berichte).
- [x] Uploadordner mit Titel und Pfad über `.statichub/uploads.yaml` festlegen, bei Hugo auch unter `assets/`.
- [x] Projektanalyse: Theme-Submodule lesen und Ordner ohne Textdateien vollständig auflisten.
- [x] Skills per URL laden, je Quellrepository auswählen und der KI als schreibgeschützte Anleitung anbieten.
- [x] Theme und Hugo-Konfiguration beim Bearbeiten lesen und durchsuchen, Dialog als Sprechblasen zeigen.
- [x] KI-Antworten im Dialog als Markdown anfordern und ohne HTML und Bilder sicher darstellen.
- [x] Vorher und Nachher im KI-Editor als Slider, nebeneinander oder als Differenz zeigen. Aufnahmen warten auf alle Bilder, auch auf `loading="lazy"`.
- [x] Abschluss der KI im Dialog deutlich anzeigen, samt Stand der Browserprüfung und Eingabefeld für weitere Änderungen.
- [ ] Praktische Abnahme der Skills mit dem echten Textmodell am Hotel-Repository.
- [ ] Praktische Abnahme der Uploadordner und des neuen Editorformulars am Hotel-Repository.
- [ ] Praktische Abnahme mit einem Hugo-Repository samt Theme-Submodul, auch mit privatem Theme.
- [ ] Abnahme am tatsächlichen Hotel-Repository inklusive CI-Ausgabe und Vergleich der Hugo-Version.
- [x] PR #33 · Auch entfallene generierte Hugo-Seiten sperren, Git-Dateiauswahl und Textprüfung auslagern und HTML-Endungen zentral halten.
- [x] Geprüfte Seiten bei KI-Analysefehlern behalten, Abschluss von Lesewerkzeugen trennen und mit den 68 statischen Hotelseiten an Qwen prüfen.
- [x] Private Referenzbilder für Vision-Textprofile am Entwurf und im Dialog. Prüfung, Größenbegrenzung, Metadatenentfernung, getrennte Modellübergabe und Ausschluss vom Git-Export getestet.
- [x] Fehlgeschlagene KI-Runde mit bisherigem Dialog und letztem Vorschlag wiederholen. Angepasste Modellgrenzen, Doppelklick, Git-Stand, Rechte und Verbrauch prüfen.
- [x] KI-Protokoll je Editor-Dialog mit Metadaten, verschlüsselter Admin-Diagnose, Aufbewahrung, Zugriffstests und JSON-Export.
- [x] Kontext pro Bearbeitung schätzen, Leseergebnisse und Suche paginieren, ältere Werkzeuggruppen lokal verdichten. Große HTML-Datei und fortlaufende Teilzugriffe getestet.
- [x] Getrennte Aufruflimits, Warnung und verschlüsselte Pause mit Fortsetzung oder direkter Prüfung des Zwischenstands. Wiederaufnahme über mehrere Runner und Schutz vor erneuter Bildanfrage getestet.

## Zeitgesteuerte Datenquellen

- [x] Manifest v2, domainbezogene Freigabe, HTTPS-GET, Feldwahl und Secret-Referenzen.
- [x] Separater Datenkontext und begrenzte boolesche, numerische und Textfilter im Go-Renderer.
- [x] Persistente Zeitplanung, letzte gültige Werte, Wiederholungen und unveränderliche Datenrevisionen.
- [x] Freigabemodus, geschützte Entwürfe, Rollback-Pause, Portal und Editor mit Beispieldaten.
- [x] Beispiel Gottesdienste, Admin-Anleitung und Regressionstests.
- [x] PR #43 · Bereits als Entwurf gerenderte Daten bei Aktivierung der Automatik erneut für die Live-Schaltung berücksichtigen und ASCII-Regeln der Quellen prüfen.
- [x] PR #43 · HTTPS bei jeder Weiterleitung durchsetzen und Token-Schutz bei abgewiesenen Zielen testen.
- [ ] Praktische Abnahme mit der individuellen Kalender-API auf einer Testdomain.

## Langfristige Roadmap – Serverless Functions und dynamische Daten

- [ ] Einen versionierten Quelltyp `script.v1` für JavaScript im Website-Repository konzipieren. Ausführung in einer separaten Laufzeit mit CPU-, Speicher-, Laufzeit- und Ausgabelimits, ohne Zugriff auf Host, Plattformdatenbank und andere Domains.
- [ ] HTTP-Ziele und Secret-Referenzen je Funktion freigeben, mehrere Quellen zusammenführen und transformieren.
- [ ] Aktualisierungen durch authentifizierte Webhooks anstoßen.
- [ ] Seitenabhängigkeiten ermitteln und nur betroffene Seiten neu rendern.
- [ ] Zeitabhängige Templates, Datumsformatierung, Zeitzonen und Vergleiche mit einem reproduzierbaren Zeitpunkt ergänzen.
- [ ] Listen sortieren, gruppieren, begrenzen und filtern.

## Gebündelte Abhängigkeitsaktualisierung

- [x] Offene Updates für Django 6.1.4, django-stubs-ext 6.1.4, djlint 1.54.21 und Go 1.27.5 zusammenführen; Go-Version im Container, Dev Container und Renderer sowie Doku angleichen.
- [x] Upgrade einer lokalen PostgreSQL-Datenbank von Django 5.2.20 auf 6.1.4 erproben: vorhandene Benutzer und Domains erhalten, keine zusätzlichen Migrationen nötig.
- [x] Lokale Prüfungen: 855 nicht-browserbasierte Tests bestanden, zwei Unix-Socket-Tests durch die Umgebung blockiert; 103 gezielte Tests inklusive Upload-Browser-Regressionen bestanden.
- [ ] Vollständige Prüfsuite und Docker-Build in CI prüfen; die lokale Testumgebung verweigert Unix-Sockets.

## KI-Editor ohne Git-Kenntnisse

- [x] Alle Projektdateien ohne Einzelfreigabe bearbeiten, Rückfragen nur bei fehlenden Angaben oder Theme-Änderungen. Werkzeug `request_scope_extension` entfernt.
- [x] Nach der Freigabe im Portal selbst mergen, Prüfung im PR/MR und Merge-Commit festhalten, danach den Git-Stand automatisch neu einlesen.
- [x] Git-Begriffe aus dem Ablauf entfernen und unter „Technische Details“ sammeln.
- [x] KI-Protokoll mit ausformulierten Schritten und gekürzten Antworten, standardmäßig zugeklappt.
- [x] Rechte des Quellrepo-Tokens bei der Git-Prüfung testen und fehlende Rechte einzeln nennen.
- [ ] Praktische Abnahme mit echtem GitHub-Token, einmal mit vollständigen und einmal mit fehlenden Rechten.

## Auslieferungsknoten

Konzept: Abschnitt „Auslieferungsknoten“ in `CONCEPT.md`.

### Etappe 1 – Auslieferung
- [x] Knotenmodell mit gehashtem, widerrufbarem Token und Portalseite mit Status
- [x] Sync-Dienst auf dem Master: Sollzustand, Artefakte und Zertifikate nur für Live-Stände
- [x] Agent: geprüfter Abgleich, atomare Umschaltung, Aufräumen, Caddy-Konfiguration des Knotens
- [x] ACME-Weiterleitung über das VPN, TLS-ALPN auf dem Master abschalten
- [x] `/api/*` an den Master durchreichen, klarer 503 bei Ausfall
- [x] Compose-Dateien für Master-Zusatz und Knoten, Dokumentation
- [x] Containertest mit Master, zwei Knoten und ACME-Testserver, inklusive Ausfall des Masters
- [ ] Praktische Abnahme auf echten Hosts mit WireGuard und Let's Encrypt

### Etappe 2 – Formular-Warteschlange
- [x] `send_mail.v1` bei Ausfall des Masters verschlüsselt puffern und ohne Doppelversand nachliefern
- [x] Prüfregeln im Sollzustand, eigener interner Eingang, abgelehnte Einträge im Portal
- [x] Containertest: Eingabe während des Ausfalls, Neustart des Knotens, einmalige Zustellung danach
- [ ] Praktische Abnahme mit echtem Mailserver

### Etappe 3 – Statistik
- [x] Access-Logs der Knoten zum Master übertragen und in LogLynx auswerten
- [x] Dieselbe Prüfadresse auf Master und Knoten für DNS mit Health-Check
- [x] Containertest mit echtem LogLynx: jeder Zugriff genau einmal, auch nach Ausfall des Masters
- [ ] LogLynx überspringt beim Einlesen die erste neue Zeile, im Fork `swarnat/loglynx` beheben (betrifft das Log des Masters)
- [ ] Standardimage `swarnat/loglynx:latest` veröffentlichen, ohne Anmeldung lässt es sich nicht laden. Der Containertest nutzt deshalb `k0lin/loglynx`
- [ ] Praktische Abnahme mit echtem Knoten und DNS-Health-Check

## Neue Portaloberfläche

- [x] Portal auf den Entwurf „StaticHub Verwaltung“ umstellen: Seitenleiste, Karten, Revisionen mit Dateidifferenz, Vorschau und Freigabe, KI-Editor, Funktionen, Statistik und alle übrigen Bereiche
- [x] Browsertests für Seitenleiste, Zurück, Passwortanzeige, Bildausschnitt und Übernahme im Seitenkopf
- [ ] Praktische Abnahme durch Stefan

## Zertifikat erst nach der DNS-Umstellung

- [x] Schalter je Domain, auch beim Anlegen: ohne Anforderung stellt Caddy selbst ein Zertifikat aus, Knoten erhalten es nicht
- [x] Mit echtem Caddy geprüft, dass das Ausschalten laufende Versuche beendet und das Einschalten sofort bestellt
- [ ] Praktische Abnahme mit einer Domain, die noch auf einen anderen Server zeigt

## Vorschauadresse für den Live-Stand

- [x] Zweite feste Adresse je Domain mit denselben Zugängen, Funktionen nur simuliert, im Portal unter „Vorschau und Freigabe“
- [ ] Praktische Abnahme mit einer Domain, die noch auf einen anderen Server zeigt

## Sichere Startkonfiguration

- [x] Standard und Slim prüfen Datenbankpasswörter vor der Initialisierung sowie Django-Schlüssel, internes Token und Fernet-Schlüssel vor Migrationen. Negative Tests und zufällige Testzugänge für Compose ergänzt.
- [x] PostgreSQL und Mailpit im lokalen Compose-Projekt nur an die Loopback-Adresse binden.
- [x] Erststart mit Platzhaltern und generierten Werten im isolierten PostgreSQL-Testprojekt sowie Django-Deployment-Check mit Testwerten geprüft.

## Passwortschutz und genauere Statistik

- [x] Live-Domain mit selbst gewähltem Benutzernamen und Passwort schützen, auf Master und Knoten. Hinweis im Portal, wenn Caddy die Einstellung nicht übernimmt
- [x] Statistik nach Ländern mit der freien Datenbank von DB-IP und eigener Zeitraum bis 365 Tage, mit echtem LogLynx geprüft
- [x] Werkzeuge aus der CI und abgemeldete eigene Browser nicht mitzählen
- [x] Machbarkeit geprüft: IP-Sperre nach Aufruf von `/wp-admin/` mit dem Standard-Caddy über eine Datei je IP-Adresse
- [x] Entscheidung von Stefan: Die IP-Sperre wird nicht gebaut
- [ ] Statusfilter und mehr als 50 Adressen für eigene Zeiträume, braucht eine Erweiterung im LogLynx-Fork
- [ ] Praktische Abnahme durch Stefan

## Härtung und Optimierung

- [x] Anmeldung in Portal und Django-Admin nach Fehlversuchen für 15 Minuten bremsen
- [x] Formulareingaben, Archive und abstürzende Aufträge dürfen keinen Worker dauerhaft lahmlegen
- [x] Rate-Limit je IPv6-Netz, abgewiesene Aufrufe füllen die Datenbank nicht
- [x] Datenbankverbindungen wiederverwenden, Quelldaten nur bei Bedarf laden, Caddy-Abgleich gegen gleichzeitige Änderungen sichern
- [x] Caddy sammelt Requests vor Django, `/internal/*` ist auf der Portal-Adresse wirklich gesperrt
- [x] Container ohne unnötige Systemrechte, Admin-Schnittstelle von Caddy nur als Socket, eigenes Netz für LogLynx, begrenzte Docker-Logs
- [x] Restore ersetzt die Datenbank vollständig oder gar nicht, Worker beenden laufende Aufträge vor dem Stopp
- [x] GitHub Actions auf Commits festgelegt
- [x] Review-Jobs, die ohne Fortschritt immer wieder abbrechen, halten andere nicht mehr auf
- [x] Update einer bestehenden Installation mit allen Profilen lokal durchgespielt
- [ ] LogLynx-Fork: Nach einem Neustart geht die erste neue Logzeile verloren
- [ ] Praktische Abnahme des Updates auf dem Server durch Stefan

## Hugo-Projekte bauen und ChurchTools abfragen

### Teil 1 – Hugo-Projekte veröffentlichen
- [x] Upload mit `statichub.hugo.json` im eigenen netzlosen Container bauen, nur die Ausgabe veröffentlichen
- [x] Eigene Warteschlange, damit andere Domains nicht auf einen Hugo-Bau warten
- [x] Datenquellen schreiben nach `data/<name>.json`, täglicher Neubau nach Mitternacht für Ablaufdaten
- [x] Bildcache je Domain, Originalarchive auf die letzten fünf Uploads begrenzen
- [ ] Praktische Abnahme mit einem echten Hugo-Projekt auf einer Testdomain

### Teil 2 – Datenquelle `churchtools.v1`
- [x] Anmeldung mit Token oder Passwort, Prüfung des Kontos, Zugangsdaten nur an den angegebenen Host
- [x] Termine, Listen, Beiträge und Bilder aufbereiten, Texte entschärfen, nur Öffentliches ohne Eintrag unter `internal`
- [x] Abnahmefälle mit nachgestelltem ChurchTools testen, Beispiel und Dokumentation
- [ ] Praktische Abnahme mit echtem ChurchTools-Konto, besonders Anmeldung, Zwei-Faktor-Status und `GET /api/groups/<Nummer>`

## Projektmetadaten und modulare Website-Anleitung

- [x] Hugo- und Template-Manifeste, Quelldefinitionen und Template-Beispieldaten in `.statichub/` bündeln. Bestehende Pfade weiter lesen und mehrdeutige Archive ablehnen.
- [x] Git-Editor, Renderer, Beispiele, CI-Anleitungen und Umstellung dokumentieren. Private Dateien, Ausgabe und Versionswechsel testen.
- [x] Kurze SKILL.md mit optionalen Anleitungen für Deployment, Datenquellen, ChurchTools, Formulare und Editor. JSON-Beispiele mit den Projektparsern prüfen.
