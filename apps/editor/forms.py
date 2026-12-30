"""Auftragsentwürfe stets gegen das serverseitige Seiteninventar prüfen."""

from typing import Any, ClassVar

from django import forms
from django.core.exceptions import ValidationError

from .models import EditDraft, RepositoryCheck
from .validators import validate_directory
from .workspace import source_path


def new_page_path(url: str) -> str:
    if not url.startswith("/") or url == "/" or not url.endswith(("/", ".html", ".htm")):
        raise ValidationError("Bitte einen Pfad wie /team/ oder /team.html angeben.")
    path = url[1:] + ("index.html" if url.endswith("/") else "")
    validate_directory(path)
    try:
        source_path(path)
    except ValueError as exc:
        raise ValidationError("Dieser Pfad ist für neue Seiten gesperrt.") from exc
    if url.endswith("/index.html") or url.startswith(("/api/", "/internal/")):
        raise ValidationError("Bitte einen freien Seitenpfad ohne index.html angeben.")
    return path


class DraftForm(forms.ModelForm[EditDraft]):
    inventory = forms.IntegerField(widget=forms.HiddenInput)
    version = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = EditDraft
        fields = ("scope", "path", "location", "title", "instruction", "allow_images")
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "scope": forms.RadioSelect(),
            "path": forms.TextInput(attrs={"list": "editor-pages", "placeholder": "/kontakt/"}),
            "instruction": forms.Textarea(
                attrs={
                    "rows": 7,
                    "placeholder": (
                        "Beschreibe in eigenen Worten, was sich ändern soll. Zum Beispiel: "
                        "Ergänze die neuen Öffnungszeiten, Montag bis Freitag 9 bis 17 Uhr."
                    ),
                }
            ),
        }

    def __init__(self, *args: Any, probe: RepositoryCheck, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.probe = probe
        self.current = self.instance.updated.isoformat() if self.instance.pk else ""
        self.initial.update(inventory=probe.pk, version=self.current)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("inventory") != self.probe.pk or data.get("version") != self.current:
            raise ValidationError("Seitenliste oder Entwurf wurde geändert. Bitte neu laden.")
        path = data.get("path", "")
        if data.get("scope") == EditDraft.Scope.SITE:
            data["path"] = ""
        elif data.get("scope") == EditDraft.Scope.PAGE:
            if path not in self.probe.pages:
                self.add_error("path", "Bitte eine vorhandene Seite auswählen.")
        elif data.get("scope") == EditDraft.Scope.NEW:
            data["location"] = ""
            self._check_new(data, path)
        if data.get("scope") != EditDraft.Scope.NEW:
            data["title"] = ""
        return data

    def _check_new(self, data: dict[str, Any], path: str) -> None:
        if not data.get("title"):
            self.add_error("title", "Bitte einen Seitentitel angeben.")
        try:
            new_page_path(path)
        except ValidationError as exc:
            self.add_error("path", exc)
        if path in self.probe.pages:
            self.add_error("path", "Unter dieser Adresse gibt es bereits eine Seite.")
