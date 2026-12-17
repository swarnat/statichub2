# Lokales Setup

Voraussetzungen: Python 3.12, [uv](https://docs.astral.sh/uv/) und Docker.

```bash
cp .env.example .env
docker compose up -d postgres mailpit
uv sync --all-groups
uv run python manage.py migrate
uv run python manage.py runserver
```

Der Health-Endpunkt `/healthz` prüft die Datenbankverbindung.

PostgreSQL läuft von Beginn an in jeder Umgebung, auch in Tests. Django verwendet eine eigene Datenbankrolle, deren Zugangsdaten über `DATABASE_URL` aus der Umgebung kommen.
