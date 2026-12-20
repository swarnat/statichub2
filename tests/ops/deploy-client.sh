#!/bin/sh
# Lokaler Test mit curl-Ersatz, auch im Alpine-Container ohne Netz.
set -eu
client=${1:-statichub-deploy}
sandbox=$(mktemp -d)
trap 'rm -rf "$sandbox"' EXIT
export sandbox PATH="$sandbox:$PATH" TMPDIR="$sandbox/tmp"
mkdir "$TMPDIR" "$sandbox/site" "$sandbox/site/.well-known"
printf 'Hallo' > "$sandbox/site/index.html"
printf 'Test' > "$sandbox/site/.well-known/test file"
export STATICHUB_URL=https://api.example.com STATICHUB_OUTPUT_DIR="$sandbox/site"
export STATICHUB_TOKEN=sh_local_test DEPLOY_RUN=test-123 DEPLOY_COMMIT=ab123
cat > "$sandbox/curl" <<'MOCK'
#!/bin/sh
set -eu
[ -z "${STATICHUB_TOKEN:-}" ]
[ "$(cat)" = "Authorization: Bearer sh_local_test" ]
case "$*" in *sh_local_test*) exit 7 ;; esac
while [ "$#" -gt 1 ]; do
    case "$1" in
        -o) out=$2; shift ;;
        --data-binary) cp "${2#@}" "$sandbox/site.tar.gz"; shift ;;
        -H) printf '%s\n' "$2" >> "$sandbox/headers"; shift ;;
    esac
    shift
done
api=https://api.example.com/api/v1/deployments/
job=00000000-0000-0000-0000-000000000001
code=200
case "$1" in
    "$api")
        code=202
        case "$scenario" in
            redirect) code=302 ;;
            foreign) echo '{"status_url":"https://other.invalid/"}' > "$out" ;;
            sync) code=201; echo '{"revision":4,"state":"live"}' > "$out" ;;
            conflict) code=409 ;;
            *) printf '{"status_url":"/api/v1/deployments/%s/"}' "$job" > "$out" ;;
        esac ;;
    "$api$job/")
        case "$scenario" in
            error) echo '{"status":"failed","error":"invalid_archive"}' > "$out" ;;
            incomplete) echo '{"status":"completed"}' > "$out" ;;
            denied) code=401 ;;
            good)
                if [ -f "$sandbox/polled" ]; then
                    echo '{"status":"completed","revision":42,"state":"draft_or_superseded"}' > "$out"
                else
                    touch "$sandbox/polled"
                    echo '{"status":"queued"}' > "$out"
                fi ;;
            *) exit 8 ;;
        esac ;;
    *) exit 9 ;;
esac
printf '%s' "$code"
MOCK
chmod +x "$sandbox/curl"
export scenario=good
"$client" > "$sandbox/log"
grep -q 'Revision 42 .* draft_or_superseded' "$sandbox/log"
tar -tzf "$sandbox/site.tar.gz" > "$sandbox/names"
grep -Fxq './.well-known/test file' "$sandbox/names"
grep -Fxq './index.html' "$sandbox/names"
[ "$(wc -l < "$sandbox/names")" -eq 2 ]
sha=$(sha256sum "$sandbox/site.tar.gz")
grep -Fxq "X-StaticHub-SHA256: ${sha%% *}" "$sandbox/headers"
cp "$sandbox/site.tar.gz" "$sandbox/first"
touch "$sandbox/site/index.html"
scenario=sync
"$client" "$sandbox/site" > "$sandbox/log"
grep -q 'Revision 4 .* live' "$sandbox/log"
cmp "$sandbox/first" "$sandbox/site.tar.gz"
if [ -n "${SAVE_ARCHIVE:-}" ]; then cp "$sandbox/first" "$SAVE_ARCHIVE"; fi
must_fail() {
    if "$client" > "$sandbox/log" 2>&1; then echo "Unerwarteter Erfolg: $scenario"; exit 1; fi
    if grep -q sh_local_test "$sandbox/log"; then exit 1; fi
}
for scenario in redirect foreign conflict error incomplete denied; do must_fail; done
scenario=sync
STATICHUB_TOKEN='' must_fail
STATICHUB_URL=http://api.example.com must_fail
ln -s index.html "$sandbox/site/link"
must_fail
[ -z "$(ls -A "$TMPDIR")" ]
