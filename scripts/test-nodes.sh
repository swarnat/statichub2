#!/bin/bash
# Master, zwei Knoten und ACME-Testserver. Ohne Hostports, ausschließlich Beispieldaten.
# Voraussetzung: docker build --target slim -t statichub:slim-local .
set -euo pipefail
tmp=$(mktemp -d)
id="sh-nodes-test-$$"
image=${STATICHUB_TEST_IMAGE:-statichub:slim-local}
host=shop.example.org
master() { docker compose -p "$id-m" -f "$tmp/master.yaml" -f "$tmp/nodes.yaml" -f "$tmp/test.yaml" --env-file "$tmp/.env" "$@"; }
node() {
    local name=$1
    shift
    STATICHUB_NODE_TOKEN=$(cat "$tmp/$name.token") STATICHUB_MASTER=master \
        docker compose -p "$id-$name" -f "$tmp/node.yaml" -f "$tmp/node-test.yaml" "$@"
}
cleanup() {
    status=$?
    if [ "$status" -ne 0 ]; then
        master logs --tail 25 node-sync django || true
        master logs caddy 2>/dev/null | grep "$host" | tail -15 || true
        node a logs --tail 40 || true
    fi
    for name in a b; do [ -f "$tmp/$name.token" ] && node "$name" down -v >/dev/null 2>&1; done
    master down -v >/dev/null 2>&1
    docker network rm "$id" >/dev/null
    rm -rf "$tmp"
    exit "$status"
}
unset COMPOSE_PROFILES COMPOSE_FILE
prepare() { sed -e "s@swarnat/statichub:slim@$image@" -e '/^    ports:/,/^    [a-z]\|^  [a-z]\|^$/{/^    ports:\|^      - /d}' "$1"; }
prepare deploy/compose.slim.yaml > "$tmp/master.yaml"
prepare deploy/compose.nodes.yaml | sed '/^  caddy:$/d' > "$tmp/nodes.yaml"
prepare deploy/compose.node.yaml > "$tmp/node.yaml"
if grep -n "ports:" "$tmp"/*.yaml; then echo "Hostports nicht entfernt" >&2; exit 1; fi
sed 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=/' deploy/env.example > "$tmp/.env"
{
    echo STATICHUB_ACME_DIRECTORY=https://pebble:14000/dir
    echo STATICHUB_WORKERS=deployment,purge,functions
} >> "$tmp/.env"
cat > "$tmp/pebble.json" <<'JSON'
{"pebble": {"listenAddress": "0.0.0.0:14000", "managementListenAddress": "0.0.0.0:15000",
  "certificate": "/test/certs/localhost/cert.pem", "privateKey": "/test/certs/localhost/key.pem",
  "httpPort": 80, "tlsPort": 443, "ocspResponderURL": "", "externalAccountBindingRequired": false}}
JSON
cat > "$tmp/test.yaml" <<YAML
services:
  caddy:
    environment: {SSL_CERT_FILE: /pebble/pebble.minica.pem}
    volumes: ["$tmp/certs:/pebble:ro"]
    networks: {default: {}, vpn: {aliases: [master]}}
  pebble:
    image: ghcr.io/letsencrypt/pebble:latest
    command: ["-config", "/pebble.json", "-dnsserver", "dns:8053"]
    environment: {PEBBLE_VA_NOSLEEP: "1", PEBBLE_WFE_NONCEREJECT: "0"}
    volumes: ["$tmp/pebble.json:/pebble.json:ro"]
    networks: [default, vpn]
  dns:
    image: ghcr.io/letsencrypt/pebble-challtestsrv:latest
    command: ["-defaultIPv6", "", "-http01", "", "-https01", "", "-tlsalpn01", "", "-doh", ""]
networks:
  vpn: {external: true, name: "$id"}
YAML
# Eindeutiger Name, denn im gemeinsamen Testnetz heißen alle drei Caddys „caddy“.
cat > "$tmp/node-test.yaml" <<YAML
services:
  agent: {environment: {STATICHUB_NODE_INTERVAL: "1", STATICHUB_CADDY_ADMIN: "edge:2019"}, networks: [default, vpn]}
  caddy: {networks: {default: {aliases: [edge]}, vpn: {}}}
networks:
  vpn: {external: true, name: "$id"}
YAML
docker network create "$id" >/dev/null
trap cleanup EXIT
mkdir "$tmp/certs"
pebble=$(docker create ghcr.io/letsencrypt/pebble:latest)
docker cp "$pebble:/test/certs/pebble.minica.pem" "$tmp/certs/"
docker rm "$pebble" >/dev/null

shell() { master exec -T django python -c "import django; django.setup()
$1"; }
upload() { shell "
import io, zipfile
from apps.domains.models import DeployToken, Domain
from apps.releases.services import UploadMeta, accept_upload
buf = io.BytesIO()
with zipfile.ZipFile(buf, 'w') as z:
    z.writestr('index.html', '$1'); z.writestr('gleich.txt', 'unverändert')
buf.seek(0)
token, _ = DeployToken.issue(Domain.objects.get(), 'ci')
accept_upload(token, buf, UploadMeta())"; }
address() { docker inspect -f "{{(index .NetworkSettings.Networks \"$id\").IPAddress}}" "$(node "$1" ps -q caddy)"; }
# Ruft eine Website über einen bestimmten Knoten ab und prüft das Zertifikat gegen Pebble.
fetch() {
    local ip
    ip=$(address "$1")
    docker run --rm --network "$id" -v "$tmp/certs:/c:ro" --entrypoint curl curlimages/curl:latest \
        -sS --max-time 10 --cacert /c/root.pem --resolve "$host:443:$ip" -w '\n%{http_code}' "https://$host$2" "${@:3}"
}
wait_for() {
    local expected=$1
    shift
    for _ in $(seq 25); do
        if [[ "$("$@" 2>/dev/null || true)" == *"$expected"* ]]; then return 0; fi
        sleep 1
    done
    echo "Nicht eingetroffen: $expected ($*)" >&2
    "$@" >&2 || true
    exit 1
}

master up -d --wait django
master up -d caddy node-sync pebble dns
for name in a b; do
    shell "from apps.nodes.models import Node; print(Node.issue('$name')[1])" > "$tmp/$name.token"
done
node a up -d &
node b up -d &
wait
for name in a b; do test -n "$(address "$name")"; done
docker run --rm --network "$id" curlimages/curl:latest -sSk https://pebble:15000/roots/0 > "$tmp/certs/root.pem"

echo "== Domain nur über die Knoten erreichbar, Zertifikat bestellt der Master"
master exec -T django python - <<PY
import json, urllib.request
body = json.dumps({"host": "$host", "addresses": ["$(address a)", "$(address b)"]}).encode()
urllib.request.urlopen("http://dns:8055/add-a", body, timeout=5).read()
PY
shell "from apps.domains.models import Domain; Domain.objects.create(hostname='$host')"
for name in a b; do wait_for "200" fetch "$name" /; done
upload "Stand eins"
for name in a b; do wait_for "Stand eins" fetch "$name" /; done
if master logs caddy | grep "$host" | grep -q '"challenge_type":"tls-alpn-01"'; then echo "TLS-ALPN darf nicht verwendet werden" >&2; exit 1; fi

echo "== Neuer Stand und Aufräumen"
upload "Stand zwei"
for name in a b; do wait_for "Stand zwei" fetch "$name" /; done
wait_for "current current" shell "from apps.nodes.models import Node; print(*[n.status for n in Node.objects.all()])"

echo "== Funktionen laufen über den Master"
# Ohne gültige Revision hieße der Fehler no_release.
wait_for "\"not_found\"" fetch a /api/kontakt -X POST -d x=1

echo "== Ausfall des Masters, auch mit Neustart eines Knotens"
master stop caddy django node-sync postgres
node a restart
for name in a b; do wait_for "Stand zwei" fetch "$name" /; done
wait_for "503" fetch a /api/kontakt -X POST -d x=1

echo "== Rückkehr des Masters und Widerruf"
master up -d --wait django
master up -d caddy node-sync
upload "Stand drei"
for name in a b; do wait_for "Stand drei" fetch "$name" /; done
shell "from apps.nodes.models import Node; Node.objects.get(name='b').revoke()"
upload "Stand vier"
wait_for "Stand vier" fetch a /
wait_for "Stand drei" fetch b /
echo "Alle Prüfungen bestanden."
