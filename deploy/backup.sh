#!/usr/bin/env bash
# StaticHub-Backup: PostgreSQL, Release-Dateien und Anwendungsschlüssel.
#
# Aufruf: deploy/backup.sh <Zielverzeichnis>
# Liest die Umgebung aus $STATICHUB_ENV_FILE (Standard: /etc/statichub/statichub.env).
#
# Es entstehen drei getrennte Dateien. Die Schlüsseldatei (keys-*.env) gehört an einen
# anderen Ort als Datenbank und Release-Dateien, sonst liegt der Schlüssel neben den
# verschlüsselten Secrets.
set -euo pipefail

ENV_FILE="${STATICHUB_ENV_FILE:-/etc/statichub/statichub.env}"
TARGET="${1:?Aufruf: backup.sh <Zielverzeichnis>}"

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
: "${DATABASE_URL:?DATABASE_URL fehlt in $ENV_FILE}"
: "${STATICHUB_RELEASE_ROOT:?STATICHUB_RELEASE_ROOT fehlt in $ENV_FILE}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
mkdir -p "$TARGET"

# Reihenfolge: erst die Datenbank, dann die Dateien. Artefakte sind unveränderlich und
# kommen nur hinzu. Die Dateien enthalten also mindestens alles, worauf die Datenbank zeigt.
pg_dump --format=custom --no-owner --file "$TARGET/db-$STAMP.dump" "$DATABASE_URL"

RELEASE_PARENT="$(dirname "$STATICHUB_RELEASE_ROOT")"
RELEASE_NAME="$(basename "$STATICHUB_RELEASE_ROOT")"
tar --exclude="$RELEASE_NAME/.staging" -C "$RELEASE_PARENT" -cf "$TARGET/releases-$STAMP.tar" "$RELEASE_NAME"

cp "$ENV_FILE" "$TARGET/keys-$STAMP.env"

(cd "$TARGET" && sha256sum "db-$STAMP.dump" "releases-$STAMP.tar" "keys-$STAMP.env" > "SHA256SUMS-$STAMP")
echo "Backup $STAMP geschrieben nach $TARGET"
echo "WICHTIG: keys-$STAMP.env getrennt von den übrigen Dateien aufbewahren."
