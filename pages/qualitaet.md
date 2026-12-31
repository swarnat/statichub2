# Qualitätssicherung

Für die lokalen Prüfungen und GitHub Actions gilt der folgende Umfang. Nach Änderungen in `renderer/` prüft und baut `make verify-renderer` das Programm vor den Python-Integrationstests neu.

- Go 1.27.5 mit gofmt, go vet, Tests und Coverage-Bericht für SonarQube
- Ruff (Lint und Format, inklusive Sicherheitsregeln), mypy im strict-Modus
- bandit, pip-audit, gitleaks
- Django-Check und Migrationsprüfung
- pytest mit Branch-Coverage, Schwelle 80 %
- JavaScript-Coverage aus den Chromium-Tests für Portal-Uploads und Bildvergleich als LCOV-Bericht für SonarQube
- SonarQube mit Quality Gate. Prüfe am Pull Request auch bei grünem Gate die neuen Issues.
- Doku-Build mit `mkdocs build --strict`
- hadolint für das `Dockerfile`, Compose-Prüfung und PostgreSQL-Erststart mit drei Dateien inklusive Prüfung der Anwendungsrolle sowie Template-Beispiel unter UID 10001, Desktop- und Mobil-Screenshots im gebauten Produktionsimage ohne Netzwerkzugriff (CI-Job `docker`)

```bash
make verify-renderer
uv sync --all-groups --frozen
sh deploy/install-hugo.sh .venv/bin
uv run ruff check . && uv run mypy . && uv run pytest
```

## Python-Abhängigkeiten

Dependabot prüft täglich um 05:15 UTC die Python-Abhängigkeiten mit `uv`.
Eine verfügbare neuere Version schlägt es per Pull Request für das Lockfile vor.
Prüfe die CI vor dem Merge. Erst das aktualisierte Image und das anschließende
[Update der Container](betrieb.md) bringen die Änderung auf den Server.

Lokal führt `uv run --frozen python -m scripts.audit` dieselbe Sicherheitsprüfung
wie die CI aus. Für Pillow 13.0.0 gilt eine Ausnahme für
[CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9).
StaticHub verwendet die betroffenen Rechenoperationen in `ImageMath` nicht.
Jede andere Pillow-Version wird vollständig geprüft. Weitere Sicherheitsmeldungen
bleiben auch bei 13.0.0 aktiv. Vor dem Einsatz von `ImageMath` muss die Ausnahme
neu bewertet werden. Mit `uv run pip-audit` siehst du alle Befunde ohne Ausnahme.

## KI-Editor mit echtem Textmodell

Im lokalen Testsystem mit PostgreSQL kannst du einen OpenAI-kompatiblen HTTPS-Endpunkt ohne API-Schlüssel prüfen. Das Modell erhält die englischen Testvorlagen, den Auftrag und die angeforderten Dateien einer fiktiven Café-Website oder eines synthetischen Hugo-Hotels. Für den Hoteltest wähle `tests/editor/test_projects.py::test_hotel_live` im selben Aufruf. Mit `tests/editor/test_projects.py::test_discovery_live` prüfst du, ob das Modell selbstständig den Generator eines synthetischen JSON-Projekts findet und im Projekt-Memory benennt. Die Anfrage kann beim Anbieter Kosten verursachen. Ohne beide Testvariablen überspringt die Suite den Test.

```bash
STATICHUB_TEST_EDITOR_ENDPOINT=https://modell.example.org/v1 \
STATICHUB_TEST_EDITOR_MODEL=modellname \
uv run pytest -o addopts= -q tests/editor/test_live.py
```

Der Test startet den Auftrag im Portal und prüft das geänderte Copyright in beiden HTML-Dateien. Alle anderen Inhalte müssen bytegenau erhalten bleiben. Playwright vergleicht beide Seiten auf Desktop und Mobilgeräten. Es werden keine echten Repositorys gelesen oder beschrieben.

## Mutation-Testing

Coverage zeigt, welche Zeilen laufen, aber nicht, ob die Tests Fehler bemerken. Für die sicherheitsrelevanten Module (Rechteprüfung `apps/domains/permissions.py`, Archiv-Upload `apps/releases/archive.py`) verändert [mutmut](https://github.com/boxed/mutmut) den Code gezielt (zum Beispiel `>` zu `>=`) und prüft, ob mindestens ein Test fehlschlägt.

```bash
uv run mutmut run        # dauert etwa eine Minute
uv run mutmut results    # überlebende Mutanten
uv run mutmut show <name>  # Änderung anzeigen
```

Stand: 194 von 199 Mutanten werden erkannt, alle Mutanten der Rechteprüfung. Die fünf überlebenden verhalten sich wie das Original (zum Beispiel liest `read(5)` statt `read(4)` bei einer Magic-Number-Prüfung dasselbe Ergebnis). Das Mutation-Testing läuft manuell und nicht in der CI. Das Verzeichnis `mutants/` ist temporär und wird nicht versioniert.

## Browser-Szenarien

`tests/portal/test_browser_scenarios.py` (Marker `browser`) bedient das Portal in echtem Chromium: Anmeldung, Tabwechsel per HTMX ohne Neuladen der Seite, Browser-Zurück, Statusmeldung in der `aria-live`-Region, Bestätigungsdialog beim Entfernen, sichtbarer Tastaturfokus und die Prüfung, dass die strikte CSP nie verletzt wird.

## Docker-Image veröffentlichen

Die GitHub Action `Docker Image veröffentlichen` lädt nach einem Merge in `main` die Tags `swarnat/statichub:latest` und `swarnat/statichub:slim` auf Docker Hub. Für einen Release setzt du auf dem gewünschten Stand von `main` einen Git-Tag, etwa mit `git tag v1.2.0 && git push origin v1.2.0`. Docker Hub erhält dann `v1.2.0` und `v1.2.0-slim`. Die CI prüft Slim mit einem Upload durch Caddy bis zur Auslieferung der Website. Pull Requests veröffentlichen keine Images.

Die Action benötigt die Repository-Secrets `DOCKERHUB_USERNAME` und `DOCKERHUB_TOKEN`. Beschränke das Token auf Schreibrechte für `swarnat/statichub`. Für einen manuellen Build im Repository stehen `make build` und `make build-slim` bereit. Mit Veröffentlichungsrechten und nach `docker login` baut und veröffentlicht `make push` das Image mit dem Tag `latest`.
