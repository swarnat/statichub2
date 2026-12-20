"""Gesundheitsprüfung für den Django-Container (läuft im Container, ohne curl)."""  # noqa: INP001  # eigenständiges Skript, kein Paket

import os
import urllib.request

from config.platform_hosts import platform_hosts

request = urllib.request.Request(  # feste lokale Adresse
    "http://127.0.0.1:8000/healthz",
    headers={"Host": platform_hosts(os.environ)[0], "X-Forwarded-Proto": "https"},
)
urllib.request.urlopen(request, timeout=3).read()  # noqa: S310  # feste lokale Adresse
