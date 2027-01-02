# Lokales Setup

## Empfohlen: Dev Container in VS Code

Voraussetzungen: Docker und die VS-Code-Erweiterung „Dev Containers“. Ordner in VS Code öffnen und „Reopen in Container“ wählen. VS Code startet dann automatisch Entwicklungsumgebung, PostgreSQL und Mailpit, installiert die Abhängigkeiten und führt die Migrationen aus. Beim Schließen des Fensters werden alle drei Dienste wieder gestoppt. Die Datenbank bleibt in einem Docker-Volume erhalten.

- Django: `uv run python manage.py runserver` (Port 8000 wird weitergeleitet)
- Mailpit-Oberfläche: Port 8025
- Die virtuelle Umgebung liegt im Container unter `/home/vscode/.venv` und kollidiert nicht mit einer `.venv` auf dem Host.

Der Dev Container nutzt eigene Container und Ports. Ein parallel gestartetes `docker compose up` im Projektordner belegt den Host-Port 5432, das stört den Dev Container nicht.

## Ohne Dev Container

Für die vollständigen Tests brauchst du Linux (amd64 oder arm64), Python 3.12, [uv](https://docs.astral.sh/uv/), Docker, Make, Go 1.27.5 und einen C-Compiler mit Linux-Headern. Der Dev Container bringt den Compiler und Go mit.

```bash
cp .env.example .env
docker compose up -d postgres mailpit
uv sync --all-groups --frozen
make verify-renderer
uv run python manage.py migrate
uv run python manage.py runserver
```

Das lokale Compose-Projekt bindet PostgreSQL (5432), Mailpit-SMTP (1025) und die [Mailpit-Oberfläche](http://127.0.0.1:8025/) an `127.0.0.1`. Greife vom Docker-Host aus darauf zu. Bei bereits laufenden Containern übernimmt `docker compose up -d postgres mailpit` die geänderten Portbindungen.

Der Health-Endpunkt `/healthz` prüft die Datenbankverbindung. Das Lockfile verwendet Django 6.1; PostgreSQL 16 aus Compose erfüllt dessen Mindestanforderung (PostgreSQL 15).

PostgreSQL läuft von Beginn an in jeder Umgebung, auch in Tests. Django verwendet eine eigene Datenbankrolle, deren Zugangsdaten über `DATABASE_URL` aus der Umgebung kommen.
