# Lokales Setup

## Empfohlen: Dev Container in VS Code

Voraussetzungen: Docker und die VS-Code-Erweiterung „Dev Containers“. Ordner in VS Code öffnen und „Reopen in Container“ wählen. VS Code startet dann automatisch Entwicklungsumgebung, PostgreSQL und Mailpit, installiert die Abhängigkeiten und führt die Migrationen aus. Beim Schließen des Fensters werden alle drei Dienste wieder gestoppt. Die Datenbank bleibt in einem Docker-Volume erhalten.

- Django: `uv run python manage.py runserver` (Port 8000 wird weitergeleitet)
- Mailpit-Oberfläche: Port 8025
- Die virtuelle Umgebung liegt im Container unter `/home/vscode/.venv` und kollidiert nicht mit einer `.venv` auf dem Host.

Der Dev Container nutzt eigene Container und Ports. Ein parallel gestartetes `docker compose up` im Projektordner belegt den Host-Port 5432, das stört den Dev Container nicht.

## Ohne Dev Container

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
