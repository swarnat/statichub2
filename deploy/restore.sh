#!/usr/bin/env bash
# StaticHub-Restore: PostgreSQL und Release-Dateien zurückspielen und prüfen.
#
# Aufruf: deploy/restore.sh <Backup-Verzeichnis> <Zeitstempel>
# Voraussetzungen:
#   - $STATICHUB_ENV_FILE (Standard: /etc/statichub/statichub.env) wurde aus keys-<Zeitstempel>.env
#     wiederhergestellt, damit der Anwendungsschlüssel stimmt.
#   - Die Zieldatenbank existiert und gehört der Django-Rolle. Sie wird überschrieben.
#   - Die Dienste statichub-django, -review-worker und -function-worker sind gestoppt.
set -euo pipefail

ENV_FILE="${STATICHUB_ENV_FILE:-/etc/statichub/statichub.env}"
SOURCE="${1:?Aufruf: restore.sh <Backup-Verzeichnis> <Zeitstempel>}"
STAMP="${2:?Aufruf: restore.sh <Backup-Verzeichnis> <Zeitstempel>}"
APP_DIR="${STATICHUB_APP_DIR:-/opt/statichub}"

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
: "${DATABASE_URL:?DATABASE_URL fehlt in $ENV_FILE}"
: "${STATICHUB_RELEASE_ROOT:?STATICHUB_RELEASE_ROOT fehlt in $ENV_FILE}"

(cd "$SOURCE" && sha256sum --check "SHA256SUMS-$STAMP")

pg_restore --clean --if-exists --no-owner --dbname "$DATABASE_URL" "$SOURCE/db-$STAMP.dump"

RELEASE_PARENT="$(dirname "$STATICHUB_RELEASE_ROOT")"
mkdir -p "$RELEASE_PARENT"
tar -C "$RELEASE_PARENT" -xf "$SOURCE/releases-$STAMP.tar"

cd "$APP_DIR"
export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-config.settings.prod}"
# Zeiger und Datenbank angleichen, falls beide zu verschiedenen Zeitpunkten gesichert wurden.
"$APP_DIR/.venv/bin/python" manage.py reconcile_releases
# Prüfung: Release-Zeiger zeigen auf vorhandene Artefakte, Secrets sind entschlüsselbar.
"$APP_DIR/.venv/bin/python" manage.py verify_restore
echo "Restore abgeschlossen. Dienste starten und die Caddy-Konfiguration neu erzeugen (sync_caddy)."
