#!/bin/sh
# Startet den Django-Container: Migrationen, statische Dateien, Caddy-Konfiguration, dann der Server.
set -eu
python -m config.production_credentials
python manage.py migrate --noinput
python manage.py scope_artifacts
python manage.py collectstatic --noinput
# Schreibt die Caddyfile, damit Caddy starten kann. Der Reload übernimmt später Django selbst.
python manage.py sync_caddy --no-reload
exec "$@"
