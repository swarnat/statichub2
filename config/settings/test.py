"""Testläufe. Läuft wie Produktion gegen PostgreSQL."""

# Django-Konvention für Settings-Module.
from .base import *  # noqa: F403  # NOSONAR

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Die Review-Sperre wird in den eigenen Review-Tests gezielt eingeschaltet.
REVIEW_GATE_ENABLED = False
