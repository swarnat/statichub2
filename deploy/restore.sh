#!/usr/bin/env bash
# StaticHub-Restore im Docker-Betrieb.
#
# Aufruf: ./restore.sh <Backup-Verzeichnis> <Zeitstempel>
#
# Voraussetzungen: .env ist aus keys-<Zeit>.env zurückgespielt, die Dienste sind
# gestoppt (`docker compose down`, Volumes bleiben erhalten oder sind neu und leer).
# Das Skript startet nur PostgreSQL, spielt Datenbank und Dateien ein, gleicht die
# Live-Zeiger ab und prüft den Zusammenhang. Danach startest du die Dienste.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="${1:?Aufruf: restore.sh <Backup-Verzeichnis> <Zeitstempel>}"
STAMP="${2:?Zeitstempel fehlt (zum Beispiel 20260101T120000Z)}"
compose() { docker compose --project-directory "$DIR" --env-file "$DIR/.env" "$@"; }

(cd "$SRC" && sha256sum -c "SHA256SUMS-$STAMP" --ignore-missing)
if ! cmp -s "$SRC/keys-$STAMP.env" "$DIR/.env"; then
    echo ".env weicht von keys-$STAMP.env ab. Zuerst den Schlüssel zurückspielen." >&2
    exit 1
fi

compose up -d --wait postgres
# Erst vollständig lesen, dann in einer Transaktion ersetzen. Auch Tabellen einer neueren
# Version verschwinden, und bei einem Fehler bleibt der bisherige Stand erhalten.
compose exec -T postgres bash -euc '
    work=$(mktemp -d)
    trap "rm -rf $work" EXIT
    cat > "$work/dump"
    echo "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;" > "$work/sql"
    pg_restore --no-owner -f - "$work/dump" >> "$work/sql"
    psql -qX -1 -v ON_ERROR_STOP=1 -U statichub_app -d statichub -f "$work/sql" > /dev/null
' < "$SRC/db-$STAMP.dump"

compose run --rm --no-deps -T --entrypoint tar django -C /data -xf - < "$SRC/releases-$STAMP.tar"

compose run --rm --no-deps --entrypoint python django manage.py migrate --noinput
compose run --rm --no-deps --entrypoint python django manage.py scope_artifacts
compose run --rm --no-deps --entrypoint python django manage.py reconcile_releases
compose run --rm --no-deps --entrypoint python django manage.py verify_restore
echo "Restore $STAMP eingespielt und geprüft. Jetzt: docker compose up -d"
