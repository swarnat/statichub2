"""App-Konfiguration."""

from django.apps import AppConfig


class PortalConfig(AppConfig):
    """Benutzerportal (HTMX), unabhängig vom Django-Admin."""

    name = "apps.portal"
