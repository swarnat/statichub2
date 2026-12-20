"""Simuliert die Basic-Auth-Kopfzeile des Browsers."""

import base64


def basic(password: str, username: str = "guest") -> str:
    return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
