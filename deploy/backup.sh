#!/usr/bin/env bash
# StaticHub-Backup im Docker-Betrieb: PostgreSQL, Release-Volume und Anwendungsschlüssel.
#
# Aufruf: deploy/backup.sh <Zielverzeichnis>
#
# Es entstehen drei getrennte Dateien. Die Schlüsseldatei (keys-*.env) gehört an einen
# anderen Ort als Datenbank und Release-Dateien, sonst liegt der Schlüssel neben den
# verschlüsselten Secrets.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${1:?Aufruf: backup.sh <Zielverzeichnis>}"
compose() { docker compose -f "$DIR/compose.yaml" --env-file "$DIR/.env" "$@"; }

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
mkdir -p "$TARGET"

# Reihenfolge: erst die Datenbank, dann die Dateien. Artefakte sind unveränderlich und
# kommen nur hinzu. Die Dateien enthalten also mindestens alles, worauf die Datenbank zeigt.
compose exec -T postgres pg_dump --format=custom --no-owner -U statichub_app statichub \
    > "$TARGET/db-$STAMP.dump"

compose run --rm --no-deps -T --entrypoint tar django \
    --exclude=releases/.staging -C /data -cf - releases > "$TARGET/releases-$STAMP.tar"

cp "$DIR/.env" "$TARGET/keys-$STAMP.env"

(cd "$TARGET" && sha256sum "db-$STAMP.dump" "releases-$STAMP.tar" "keys-$STAMP.env" > "SHA256SUMS-$STAMP")
echo "Backup $STAMP geschrieben nach $TARGET"
echo "WICHTIG: keys-$STAMP.env getrennt von den übrigen Dateien aufbewahren."
