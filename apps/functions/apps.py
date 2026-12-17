from django.apps import AppConfig


class FunctionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.functions"
    label = "functions"
    verbose_name = "Dynamische Funktionen"

    def ready(self) -> None:
        from apps.releases.services import register_review_gate  # noqa: PLC0415

        from .snapshot import functions_gate  # noqa: PLC0415

        register_review_gate(functions_gate)
