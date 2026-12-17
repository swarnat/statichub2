"""App-Konfiguration."""

from django.apps import AppConfig


class ReviewsConfig(AppConfig):
    """Visueller Review: Inventar, Screenshots, Vergleich, Freigabesperre."""

    name = "apps.reviews"

    def ready(self) -> None:
        from apps.releases.services import register_review_gate  # noqa: PLC0415

        from .gate import review_gate  # noqa: PLC0415

        register_review_gate(review_gate)
