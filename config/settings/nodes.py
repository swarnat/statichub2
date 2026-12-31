"""Sync-Dienst für Auslieferungsknoten. Liest Zertifikatsschlüssel und läuft deshalb getrennt."""

# Django-Konvention für Settings-Module.
from .prod import *  # noqa: F403  # NOSONAR

ROOT_URLCONF = "config.node_urls"
# Keine Sitzungen und keine Hostweiche. Jede Ansicht prüft das Knoten-Token.
MIDDLEWARE = []
# Erreichbar nur über Caddys VPN-Eingang, der Host-Header ist dort die VPN-Adresse.
ALLOWED_HOSTS = ["*"]
