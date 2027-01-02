#!/bin/bash
# Eigenes Testprojekt ohne Hostports oder Internetzugriff, ausschließlich Beispieldaten.
set -euo pipefail
tmp=$(mktemp -d)
project="sh-slim-test-$$"
compose() {
    docker compose -p "$project" -f "$tmp/compose.yaml" --env-file "$tmp/.env" "$@"
}
unset COMPOSE_PROFILES
sed -e 's@swarnat/statichub:slim@statichub:slim-local@' -e '/^    ports:/,+3d' \
    deploy/compose.slim.yaml > "$tmp/compose.yaml"
printf '\nnetworks:\n  default:\n    internal: true\n' >> "$tmp/compose.yaml"
sed 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=/' deploy/env.example | bash scripts/test-credentials.sh > "$tmp/.env"
echo DJANGO_SSL_REDIRECT=false >> "$tmp/.env"
test "$(compose config --services | sort | xargs)" = "caddy django postgres"
trap 'compose down -v' EXIT
compose up -d --wait django
compose exec -T -e STATICHUB_CADDY_AUTO_SYNC=false django python - <<'PY'
import django, importlib.util, shutil
django.setup()
from django.conf import settings
from apps.domains.models import Domain
from apps.ops.caddy import render_caddyfile, RenderOptions, validate
assert all(importlib.util.find_spec(m) is None for m in ("PIL", "playwright", "pypdf"))
assert not shutil.which("hugo")
# Auch ohne angefordertes Zertifikat muss die Prüfung als Produktionsbenutzer gelingen.
Domain.objects.create(hostname="shop.example.org", certificate_enabled=False)
validate(render_caddyfile())
settings.CADDY_CONFIG_PATH.write_text(render_caddyfile(RenderOptions(https=False)))
PY
compose up -d caddy
compose exec -T django python - <<'PY'
import django, io, json, time, zipfile
from http.client import HTTPConnection
django.setup()
from apps.domains.models import Domain, DeployToken
from django.conf import settings

def request(host, path, body=None, expected=200):
    headers = {"Host": host}
    if host == settings.API_HOST:
        headers.update({"Authorization": "Bearer " + token, "Content-Type": "application/octet-stream"})
    conn = HTTPConnection("caddy", timeout=5)
    conn.request("GET" if body is None else "POST", path, body, headers)
    response = conn.getresponse()
    content = response.read()
    conn.close()
    assert response.status == expected, response.status
    return content

domain = Domain.objects.get()
_, token = DeployToken.issue(domain, "ci")
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as archive:
    archive.writestr("index.html", "Slim OK")
for _ in range(30):
    try:
        request(domain.hostname, "/")
        break
    except ConnectionRefusedError:
        time.sleep(0.5)
job = json.loads(request(settings.API_HOST, "/api/v1/deployments/", buf.getvalue(), 202))
for _ in range(60):
    status = json.loads(request(settings.API_HOST, job["status_url"]))["status"]
    if status in ("completed", "failed"):
        break
    time.sleep(0.5)
assert status == "completed", status
assert request(domain.hostname, "/") == b"Slim OK"
request(domain.hostname, "/api/contact", expected=404)
PY

# Optionaler Mail-Worker im Django-Container. Keine echten Zustellversuche.
compose stop caddy
echo STATICHUB_WORKERS=deployment,purge,functions >> "$tmp/.env"
compose up -d --wait django
compose exec -T django python - <<'PY'
import django
from pathlib import Path
from django.conf import settings
django.setup()
assert settings.FEATURES.functions
assert any(b"run_function_worker" in path.read_bytes().split(b"\0")
           for path in Path("/proc").glob("[0-9]*/cmdline"))
PY

# Die Standardvariante muss dieselbe Datenbank und die veröffentlichten Dateien sehen.
compose down
sed -e 's@swarnat/statichub:latest@statichub:ci@g' -e '/^    ports:/,+3d' \
    deploy/compose.yaml > "$tmp/compose.yaml"
printf '\nnetworks:\n  default:\n    internal: true\n' >> "$tmp/compose.yaml"
cp deploy/seccomp_profile.json "$tmp/"
sed -i 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=review,funktionen/' "$tmp/.env"
test "$(compose config --services | wc -l)" -eq 9
compose up -d --wait django
compose exec -T django python manage.py verify_restore
compose exec -T django python - <<'PY'
import django
django.setup()
from django.conf import settings
from apps.domains.models import Domain
assert settings.FEATURES.review and settings.FEATURES.functions
domain = Domain.objects.get()
assert domain.live_revision_id
assert (settings.RELEASE_ROOT / "domains" / str(domain.uuid) / "live/index.html").read_bytes() == b"Slim OK"
PY
