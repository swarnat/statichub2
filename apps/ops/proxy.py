"""Gemeinsame Bausteine der Caddy-Konfiguration für Master und Knoten, ohne Datenbank."""

# Formulare und Funktionsaufrufe sind kleiner. Caddy sammelt sie vollständig, bevor Django sie
# sieht, sonst belegen wenige langsame Verbindungen alle Prozesse.
BODY_LIMIT = "2MiB"


def admin_api(address: str) -> str:
    """Admin-Schnittstelle. Ein Unix-Socket ist nur für Container mit dem Volume erreichbar."""
    if address.startswith("unix/"):
        # Jeder Zugriff darauf erfordert das Volume. Die Anwendung läuft unter anderer Kennung.
        return f"\tadmin {address}|0222"
    # Compose-Dateien vor Einführung des Sockets
    return f"\tadmin 0.0.0.0:2019 {{\n\t\torigins {address} localhost:2019\n\t}}"
