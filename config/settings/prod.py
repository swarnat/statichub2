"""Produktion hinter Caddy."""

# Django-Konvention für Settings-Module.
from .base import *  # noqa: F403  # NOSONAR
from .base import env

DEBUG = False
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("DJANGO_SSL_REDIRECT", default=True)
# Caddy fragt die TLS-Freigabe intern per HTTP ab, eine Weiterleitung gilt dort als Ablehnung.
SECURE_REDIRECT_EXEMPT = [r"^internal/tls/ask$"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
