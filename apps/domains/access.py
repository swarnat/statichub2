"""Zugangsdaten einer Live-Website. Reine Funktionen, auch für Knoten ohne Datenbank."""

import re

import bcrypt

# Der Name steht in der Caddyfile. Andere Zeichen könnten dort Platzhalter oder Blöcke bilden.
_USERNAME = re.compile(r"[A-Za-z0-9._@+-]{1,64}")
_HASH = re.compile(r"\$2b\$\d{2}\$[./A-Za-z0-9]{53}")
# bcrypt wertet nicht mehr aus.
MAX_PASSWORD_BYTES = 72
# Caddy prüft falsche Passwörter jedes Mal neu. Höhere Kosten machten Rateversuche zur Last.
_ROUNDS = 10


def is_username(value: str) -> bool:
    # `import` liest Caddy am Zeilenanfang auch in Anführungszeichen als Anweisung.
    return value != "import" and _USERNAME.fullmatch(value) is not None


def is_password_hash(value: str) -> bool:
    return _HASH.fullmatch(value) is not None


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(_ROUNDS)).decode("ascii")
