# Qualitätssicherung

Alle Prüfungen laufen lokal über pre-commit und in GitHub Actions.

- Ruff (Lint und Format, inklusive Sicherheitsregeln), mypy im strict-Modus
- bandit, pip-audit, gitleaks
- Django-Check und Migrationsprüfung
- pytest mit Branch-Coverage, Schwelle 80 %
- SonarQube mit Quality Gate
- Doku-Build mit `mkdocs build --strict`
- hadolint für das `Dockerfile`, Compose-Prüfung und PostgreSQL-Erststart mit nur zwei Dateien inklusive Prüfung der Anwendungsrolle sowie Desktop- und Mobil-Screenshots im gebauten Produktionsimage ohne Netzwerkzugriff (CI-Job `docker`)

```bash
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

Die GitHub Action `Docker Image veröffentlichen` lädt nach einem Merge in `main` das Image `swarnat/statichub:latest` auf Docker Hub. Für einen Release setzt du auf dem gewünschten Stand von `main` einen Git-Tag, etwa mit `git tag v1.2.0 && git push origin v1.2.0`. Das Image erhält denselben Tag. Pull Requests veröffentlichen keine Images.

Die Action benötigt die Repository-Secrets `DOCKERHUB_USERNAME` und `DOCKERHUB_TOKEN`. Beschränke das Token auf Schreibrechte für `swarnat/statichub`. Für einen manuellen Build im Repository steht `make build` bereit. Mit Veröffentlichungsrechten und nach `docker login` baut und veröffentlicht `make push` das Image mit dem Tag `latest`.
