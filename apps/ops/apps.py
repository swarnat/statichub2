"""App-Konfiguration."""

from django.apps import AppConfig


class OpsConfig(AppConfig):
    """Betrieb: Caddy-Konfiguration, interne Endpunkte, Speicherüberwachung."""

    name = "apps.ops"

    def ready(self) -> None:
        from . import signals  # noqa: F401, PLC0415
