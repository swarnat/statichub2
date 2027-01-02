#!/usr/bin/env bash
# Baut das Hugo-Beispiel mit dem Dienst und den Beschränkungen aus deploy/compose.yaml.
set -euo pipefail
cd "$(dirname "$0")/.."

image=${1:-statichub:ci}
tmp=$(mktemp -d)
compose() { docker compose -p statichub-hugo-test --env-file "$tmp/.env" -f "$tmp/compose.yaml" "$@"; }
cleanup() {
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT

sed "s#swarnat/statichub:latest#$image#" deploy/compose.yaml > "$tmp/compose.yaml"
cp deploy/seccomp_profile.json "$tmp/"
sed 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=hugo/' deploy/env.example > "$tmp/.env"
compose up -d --wait --no-deps hugo

compose run --rm -T --no-deps hugo-worker python - <<'PY'
import os
import tempfile
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")
import django

django.setup()
from apps.releases import hugo

with tempfile.TemporaryDirectory() as temp:
    out = Path(temp) / "out"
    hugo.run(Path("/app/examples/hugo-site"), out)
    assert "beim Upload" in (out / "site/index.html").read_text()
    assert (out / "site/aktion/index.html").is_file()
PY
echo "Hugo-Dienst: in Ordnung"
