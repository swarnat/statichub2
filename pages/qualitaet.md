# Qualitätssicherung

Alle Prüfungen laufen lokal über pre-commit und in GitHub Actions.

- Ruff (Lint und Format, inklusive Sicherheitsregeln), mypy im strict-Modus
- bandit, pip-audit, gitleaks
- Django-Check und Migrationsprüfung
- pytest mit Branch-Coverage, Schwelle 80 %
- SonarQube mit Quality Gate
- Doku-Build mit `mkdocs build --strict`
- hadolint für das `Dockerfile`, `docker compose config` für `deploy/compose.yaml` und ein Image-Build (CI-Job `docker`)

```bash
uv run ruff check . && uv run mypy . && uv run pytest
```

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
