#!/bin/sh
# Startet den Django-Container: Migrationen, statische Dateien, Caddy-Konfiguration, dann der Server.
set -eu
python -m config.production_credentials
python manage.py migrate --noinput
python manage.py scope_artifacts
python manage.py collectstatic --noinput
# Schreibt die Caddyfile, damit Caddy starten kann. Ein schon laufendes Caddy lädt sie neu.
python manage.py sync_caddy --startup
exec "$@"
