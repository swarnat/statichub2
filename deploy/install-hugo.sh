#!/bin/sh
# Gemeinsames, geprüftes Build-Profil für Editor und Integrationstests.
set -eu
case "$(uname -m)" in
    x86_64) arch=amd64; digest=416bcfbdf5f68469ec9644dbe507da50fc21b94b69a125b059d64ed2cb4d8c27 ;;
    aarch64) arch=arm64; digest=dc070bfcc2803f068f21c6cb996a6782c8f9a2477be24bab574d51b6b280d241 ;;
    *) exit 1 ;;
esac
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL --retry 3 "https://github.com/gohugoio/hugo/releases/download/v0.152.2/hugo_extended_0.152.2_linux-$arch.tar.gz" -o "$work/archive"
printf '%s  %s\n' "$digest" "$work/archive" | sha256sum -c -
tar -xzf "$work/archive" -C "$1" hugo
