"""Installierte Dienste ergeben sich aus dem Startprofil, nie aus der Erreichbarkeit."""

from dataclasses import dataclass

from django.core.exceptions import ImproperlyConfigured


@dataclass(frozen=True)
class Features:
    review: bool
    editor: bool
    statistics: bool
    functions: bool
    purge: bool = False
    hugo: bool = False

    @property
    def hidden_permissions(self) -> tuple[str, ...]:
        fields = []
        if not self.statistics:
            fields.append("can_view_stats")
        if not self.functions:
            fields.append("can_configure_functions")
        if not self.editor:
            fields.extend(("can_edit_source", "can_publish_source"))
        return tuple(fields)


def features(*, slim: bool, profiles: str | None, workers: str) -> Features:
    # Installationen mit der bisherigen Compose-Datei kennen noch keine Profilauswahl.
    if profiles is None and not slim:
        return Features(review=True, editor=True, statistics=True, functions=True)
    enabled = set(filter(None, (profiles or "").split(",")))
    if enabled - {"review", "editor", "statistik", "funktionen", "hugo"}:
        raise ImproperlyConfigured("Unbekanntes StaticHub-Profil in COMPOSE_PROFILES.")
    if slim:
        selected = set(workers.split(","))
        if "deployment" not in selected or selected - {"deployment", "purge", "functions"}:
            raise ImproperlyConfigured(
                "STATICHUB_WORKERS benötigt deployment, optional purge und functions."
            )
        return Features(
            review=False,
            editor=False,
            statistics="statistik" in enabled,
            functions="functions" in selected,
            purge="purge" in selected,
        )
    return Features(
        "review" in enabled,
        "editor" in enabled,
        "statistik" in enabled,
        "funktionen" in enabled,
        hugo="hugo" in enabled,
    )
