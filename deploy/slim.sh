#!/bin/bash
# Docker startet die ganze Gruppe neu, sobald ein benötigter Prozess ausfällt.
set -eu
children=()
stop() {
    trap - TERM INT
    kill -TERM "${children[@]}" 2>/dev/null || true
    wait
}
trap 'stop; exit 0' TERM INT
gunicorn config.wsgi:application --bind=0.0.0.0:8000 --workers=2 --threads=2 \
    --preload --no-control-socket --timeout=120 --graceful-timeout=30 &
children+=("$!")
STATICHUB_CADDY_AUTO_SYNC=false python manage.py run_deployment_worker &
children+=("$!")
if [[ ",${STATICHUB_WORKERS:-deployment,purge}," == *,functions,* ]]; then
    python manage.py run_function_worker &
    children+=("$!")
fi
wait -n || true
echo "Ein StaticHub-Prozess wurde beendet. Die Prozessgruppe stoppt." >&2
stop
exit 1
