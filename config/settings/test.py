"""Testläufe. Läuft wie Produktion gegen PostgreSQL."""

from .base import *  # noqa: F403  # NOSONAR: Django-Konvention für Settings-Module

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Die Review-Sperre wird in den eigenen Review-Tests gezielt eingeschaltet.
REVIEW_GATE_ENABLED = False
