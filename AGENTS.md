# AGENTS.md – Anforderungen für Agenten in diesem Repository

Projekt: StaticHub, ein self-hosted Deployment-Server für statische Websites. Fachliche Vorgaben stehen in `CONCEPT.md`, der Arbeitsstand in `TODO.md`.

## Arbeitsweise

1. Lies vor jeder Arbeit `CONCEPT.md` und `TODO.md`. Arbeite etappenweise und hake erledigte Punkte in `TODO.md` ab.
2. Erstelle regelmäßig Git-Commits, mindestens einen pro abgeschlossener Teilaufgabe. Committe nur, wenn alle automatischen Prüfungen lokal grün sind. Commit-Nachrichten sind kurz und beschreiben das Warum. Hänge die vom Harness vorgegebene Co-Author-Zeile an.
3. Pushen auf `origin` ist erlaubt (Freigabe durch Stefan), aber nur mit grünen lokalen Prüfungen. `main` ist durch ein Ruleset geschützt (Pflicht-Checks `quality` und `docker`): Direktes Pushen auf `main` wird abgelehnt und nie umgangen. Pushe auf einen Branch (`chore/...`, `feat/...`) und öffne danach selbstständig den Pull Request mit ausgefüllter Beschreibung (Was, Warum, automatische Prüfungen, Testcheckliste für Stefan, offene Punkte). Das Mergen bleibt bei Stefan. Danach CI und Sonar-Ergebnis prüfen. Das Öffnen von Pull Requests ist erlaubt, das Mergen sowie GitHub-Einstellungen (zum Beispiel Branch-Protection, Secrets) und das SonarQube-Projekt bleiben bei Stefan. Nutze für GitHub das Profil `swarnat` (Repository `swarnat/statichub2`).
4. After each implementation, include a concise German checklist of what Stefan can/should test as a user. Give concrete steps and the expected result for each relevant feature; distinguish recommended acceptance checks from optional checks. Report automated checks separately and never treat them as Stefan's practical acceptance.
5. Verändere keine Produktionsinfrastruktur, kein DNS und keine echten Zugänge ohne ausdrückliche Freigabe. Alle Zugangsdaten und Domains im Repository sind Platzhalter. Nutze lokale Testdienste (PostgreSQL und Mailpit über `docker-compose.yml`).
6. Fehlt eine technische Abhängigkeit, schließe unabhängige Arbeit ab und dokumentiere die offene Prüfung in `TODO.md` und im Bericht. Melde nicht ausgeführte Prüfungen offen als solche.
7. **Pull-Request-Nachlauf:** Nach dem Öffnen eines Pull Requests wartest du 5 Minuten und prüfst dann (a) die CI-Checks (`gh pr checks`), (b) Reviews und Kommentare (`gh pr view --json reviews,comments` und die Review-Kommentare an den Zeilen über `gh api repos/<owner>/<repo>/pulls/<nr>/comments`) sowie (c) Meldungen von SonarQube (Quality Gate und neue Issues am PR). Gibt es Fehler oder Hinweise, behebst du sie auf dem Branch (lokale Prüfungen grün, Commit, Push), wartest erneut 5 Minuten und prüfst wieder. Wiederhole das, bis es keine Fehler und keine offenen Hinweise mehr gibt. Melde im Abschlussbericht, wie viele Runden nötig waren und was behoben wurde. Hinweise, die du bewusst nicht umsetzt, nennst du mit Begründung. Gilt für jeden Pull Request, den du öffnest.

## Technik

- Der Produktionsbetrieb läuft **ausschließlich in Docker-Containern** (`Dockerfile`, `deploy/compose.yaml`), Daten liegen in Docker-Volumes. Der Compose-Projektname des Betriebs ist `statichub-prod`, damit er nie mit dem Entwicklungs-Compose (`docker-compose.yml`, Projekt `statichub`) kollidiert. Keine systemd-Units, kein Betrieb direkt auf dem Host. Betriebsdokumentation beschreibt nur diesen Weg. Optionale Komponenten (zum Beispiel SMTP-Server, LogLynx) stehen nicht in den Voraussetzungen.
- Python 3.12, Django 5.2, PostgreSQL von Beginn an, auch in Tests. Abhängigkeiten über `uv` (`pyproject.toml`, `uv.lock`).
- Konfiguration und Secrets nur aus der Laufzeitumgebung (`environs`). Nie in Code, YAML, Revisionen oder Logs.
- Apps liegen unter `apps/`, Einstellungen unter `config/settings/`, Tests unter `tests/`.
- Berechtigungen werden serverseitig am konkreten Objekt geprüft, nie nur in der Oberfläche.
- **Fehler stehen immer im Docker-Log.** Wer eine Ausnahme abfängt und nur einen Status, eine Oberflächenmeldung oder einen Ersatzwert liefert, ruft vorher `log_failure()` aus `config/errorlog.py` auf. Ausgenommen sind reine Eingabeprüfungen. Unterprozesse verwerfen ihre Fehlerausgabe nicht. Meldungen nennen die konkrete Ursache, nie Secrets oder Nutzdaten.
- Datenbanktransaktionen kurz halten. Rechenintensive und externe Aktionen laufen in Hintergrundjobs.

## Frontend

- Das Frontend wird mit **HTMX** gebaut: serverseitig gerenderte Django-Templates, Teilansichten (Fragmente) für HTMX-Requests, kein SPA-Framework und kein Node-Build für das Portal.
- Nutze progressive Verbesserung: Formulare und Links funktionieren auch ohne JavaScript, HTMX ergänzt Teilaktualisierungen (`hx-get`, `hx-post`, `hx-target`, `hx-swap`).
- HTMX wird als feste Version im Repository ausgeliefert (kein CDN), damit die CSP strikt bleibt.
- Views erkennen HTMX-Requests am Header `HX-Request` und liefern dann nur das Fragment. Fragmente haben eigene Templates.
- CSRF-Schutz gilt auch für HTMX-Requests (Header `X-CSRFToken` über `hx-headers` am `body`).
- Das Portal funktioniert für Benutzer ohne Django-Admin-Zugang. Oberflächentexte sind deutsch.
- Barrierefreiheit: semantisches HTML, Labels an Formularfeldern, sichtbarer Fokus, Statusänderungen über `aria-live`.
- Templates werden mit `djlint` geprüft.

## Qualität (alles automatisiert)

Diese Prüfungen laufen lokal (pre-commit) und in der CI. Vor jedem Commit müssen sie grün sein:

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy .
uv run bandit -c pyproject.toml -r apps config
uv run yamllint -s .
uv run python manage.py check && uv run python manage.py makemigrations --check --dry-run
uv run pytest            # Branch-Coverage, Schwelle 80 %
uv run mkdocs build --strict
```

- Keine neuen Ausnahmen (`noqa`, `type: ignore`, Coverage-`omit`) ohne kurze Begründung im Code.
- Neue Funktionalität kommt immer mit Tests. Die Gesamt-Coverage bleibt über 80 %, neuer Code über 80 % (SonarQube Quality Gate).
- Abnahmekriterien aus `CONCEPT.md` werden als automatisierte Tests abgebildet, wo das technisch möglich ist.
- Sicherheitsrelevante Pfade (Rechte, Tokens, Archiv-Upload, Secrets) brauchen Negativtests.
- Tests laufen gegen PostgreSQL, nie gegen SQLite. Playwright-Tests tragen den Marker `browser`.

## Dokumentation

- Admin-Dokumentation liegt in `pages/` (MkDocs, Material-Theme, Deutsch) und wird über GitHub Pages veröffentlicht.
- Jede Etappe ergänzt die zugehörigen Seiten. Zielgruppe sind Plattform-Admins, nicht Entwickler.
- Dokumentation und Code ändern sich im selben Commit. `mkdocs build --strict` muss ohne Warnung durchlaufen.
- **Bei jeder Änderung prüfst du `pages/` auf Aktualisierungsbedarf**, nicht nur bei neuen Funktionen. Das gilt für Code, Einstellungen und Umgebungsvariablen, Management-Befehle, Units und Skripte unter `deploy/`, Abhängigkeiten und Abläufe. Gehe die Seiten durch, die das Thema berühren, und passe sie an. Nenne im Abschlussbericht, welche Seiten du geprüft und geändert hast. Auch „keine Änderung nötig“ ist ein Ergebnis, das du bewusst feststellst.
- Pflichtseite ist `pages/setup.md` („Setup auf einem Server“): Sie beschreibt die Installation von einer leeren VM bis zur Abnahme und bleibt zu Units, Beispiel-Umgebungsdatei, Verzeichnissen, Rechten und Befehlen in `deploy/` deckungsgleich. Ändert sich einer dieser Punkte, ändert sich die Seite im selben Commit.
- Die Übersicht `pages/index.md` und die Navigation in `mkdocs.yml` müssen den tatsächlichen Stand zeigen. Veraltete Statusangaben („geplant“, „in Arbeit“) werden entfernt.

## Abschlussbericht je Umsetzung

Jede Antwort nach einer Umsetzung enthält:
1. Was geändert wurde, kurz.
2. Automatische Prüfungen mit Ergebnis, getrennt aufgeführt.
3. Die deutsche Testcheckliste für Stefan (siehe Regel 4).
4. Offene Punkte und nicht ausgeführte Prüfungen.

Im Bericht steht außerdem eine Zeile zur Dokumentation: welche Seiten unter `pages/` geprüft und welche geändert wurden.

## Versionierung des Template-Renderers

Die Manifestversion beschreibt das Eingabeformat. Die Revision bindet unabhängig davon
die genaue Rendererfassung über `apps.releases.templates.version()` an das gebaute
Go-Binary und den Python-Ausgabeschritt. Jede Änderung, die Ausgabebytes oder die
Auswahl öffentlicher Dateien beeinflussen kann, muss diese Kennung ändern. Bei
Auslagerung in weitere Module die Hash-Eingaben entsprechend erweitern.
Vor der Abnahme mit `make verify-renderer` neu bauen. Für jede solche Änderung
einen Regressionstest für die Ausgabe und den Versionswechsel ergänzen. Sync- und
Async-Wiederholungen derselben Eingabe müssen die ursprüngliche Revision auch
nach einem Wechsel ohne erneutes Rendern zurückgeben.
