# Qualitätssicherung

Alle Prüfungen laufen lokal über pre-commit und in GitHub Actions.

- Ruff (Lint und Format, inklusive Sicherheitsregeln), mypy im strict-Modus
- bandit, pip-audit, gitleaks
- Django-Check und Migrationsprüfung
- pytest mit Branch-Coverage, Schwelle 80 %
- SonarQube mit Quality Gate
- Doku-Build mit `mkdocs build --strict`

```bash
uv run ruff check . && uv run mypy . && uv run pytest
```
