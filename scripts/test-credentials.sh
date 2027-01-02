#!/bin/bash
# Eigenständige Zufallswerte nur für die kurzlebigen Compose-Testprojekte.
set -euo pipefail
while IFS= read -r line; do
    case "$line" in
        STATICHUB_SECRETS_KEY=change-me) echo "STATICHUB_SECRETS_KEY=$(openssl rand -base64 32 | tr '+/' '-_')" ;;
        *=change-me) echo "${line%=*}=$(openssl rand -hex 32)" ;;
        *) printf '%s\n' "$line" ;;
    esac
done
