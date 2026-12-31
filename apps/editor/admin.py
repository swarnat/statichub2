"""Vorlagen werden im Admin nur als neue Version gespeichert."""

from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar, TypeVar

from django import forms
from django.conf import settings
from django.contrib import admin
from django.db import models
from django.db.models import QuerySet
from django.http import HttpRequest
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from apps.functions.crypto import encrypt
from apps.functions.errors import ConfigError

from .checks import enqueue_checks
from .models import (
    Connection,
    EditorSkill,
    EditRun,
    ImageGenerationProfile,
    ImageUsage,
    InferenceProfile,
    PromptVersion,
    SourceRepository,
)

if TYPE_CHECKING:
    from django.contrib.admin.options import _FieldsetSpec


T = TypeVar("T", bound=models.Model)


class SuperuserAdmin(admin.ModelAdmin[T]):
    def has_module_permission(self, request: HttpRequest) -> bool:
        return bool(settings.FEATURES.editor and request.user.is_superuser)

    def has_view_permission(self, request: HttpRequest, _obj: T | None = None) -> bool:
        return bool(settings.FEATURES.editor and request.user.is_superuser)

    def has_change_permission(self, request: HttpRequest, _obj: T | None = None) -> bool:
        return bool(settings.FEATURES.editor and request.user.is_superuser)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return bool(settings.FEATURES.editor and request.user.is_superuser)

    def has_delete_permission(self, request: HttpRequest, _obj: T | None = None) -> bool:
        return bool(settings.FEATURES.editor and request.user.is_superuser)


@admin.register(PromptVersion)
class PromptAdmin(SuperuserAdmin[PromptVersion]):
    list_display = ("id", "purpose", "domain", "created_at", "author")
    list_filter = ("purpose", "domain")
    list_select_related = ("domain", "author")
    fields = ("domain", "purpose", "text")

    def has_delete_permission(
        self, _request: HttpRequest, _obj: PromptVersion | None = None
    ) -> bool:
        return False

    def save_model(
        self,
        request: HttpRequest,
        obj: PromptVersion,
        _form: object,
        _change: bool,  # noqa: FBT001 - Django übergibt das Flag positional.
    ) -> None:
        obj.pk = None
        obj.author_id = request.user.pk
        obj.save(force_insert=True)


C = TypeVar("C", bound=Connection)


class CredentialForm(forms.ModelForm[C]):
    endpoint = forms.URLField(label="API-Basisadresse", assume_scheme="https", max_length=200)
    credential = forms.CharField(
        label="Neuer API-Schlüssel oder Zugriffstoken",
        widget=forms.PasswordInput,
        required=False,
        max_length=4000,
        help_text="Leer lässt den vorhandenen Wert unverändert.",
    )
    remove_key = forms.BooleanField(label="Schlüssel entfernen", required=False)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        key = data.get("credential")
        if key and data.get("remove_key"):
            raise forms.ValidationError("Entweder ersetzen oder entfernen.")
        if data.get("remove_key"):
            self.instance.ciphertext = ""
        elif key:
            try:
                self.instance.ciphertext = encrypt(key)
            except ConfigError as exc:
                raise forms.ValidationError(
                    "Verschlüsselungsschlüssel der Installation prüfen."
                ) from exc
        elif self.instance.ciphertext and {
            "endpoint",
            "provider",
            "project",
            "domain",
        }.intersection(self.changed_data):
            raise forms.ValidationError(
                "Bei Zielwechsel den Schlüssel neu eingeben oder entfernen."
            )
        if (
            isinstance(self.instance, SourceRepository)
            and data.get("enabled")
            and not self.instance.ciphertext
        ):
            raise forms.ValidationError("Zur Aktivierung ist ein Zugriffstoken erforderlich.")
        return data


class ProfileForm(CredentialForm[Connection]):
    pass


class RepositoryForm(CredentialForm[SourceRepository]):
    endpoint = forms.URLField(
        label="Eigene Git-API-Adresse",
        required=False,
        assume_scheme="https",
        max_length=200,
        help_text="Nur für eigene Instanzen. Beispiel für GitLab: https://git.example.org/api/v4. "
        "Die Adresse muss in STATICHUB_EDITOR_ENDPOINTS freigegeben sein.",
    )
    credential = forms.CharField(
        label="Zugriffstoken",
        required=False,
        max_length=4000,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Für die Aktivierung erforderlich. Leer lassen behält das gespeicherte Token.",
    )
    remove_key = forms.BooleanField(label="Zugriffstoken entfernen", required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not self.instance.custom_server:
            self.initial["endpoint"] = ""


@admin.register(InferenceProfile, ImageGenerationProfile)
class ConnectionAdmin(SuperuserAdmin[Connection]):
    form = ProfileForm


@admin.register(EditorSkill)
class SkillAdmin(SuperuserAdmin[EditorSkill]):
    list_display = ("title", "url", "status_text", "loaded")
    fields = ("url", "status_text", "name", "description", "loaded", "text")
    readonly_fields = ("status_text", "name", "description", "loaded", "text")
    actions = ("reload",)
    formfield_overrides: ClassVar[dict[Any, Any]] = {models.URLField: {"assume_scheme": "https"}}

    @admin.display(description="Skill")
    def title(self, obj: EditorSkill) -> str:
        return obj.name or "Noch ohne Namen"

    @admin.display(description="Status")
    def status_text(self, obj: EditorSkill) -> str:
        return obj.status

    @admin.action(description="Skills neu laden", permissions=["change"])
    def reload(self, request: HttpRequest, queryset: QuerySet[EditorSkill]) -> None:
        count = queryset.update(requested=timezone.now())
        self.message_user(
            request, f"{count} Skill(s) eingereiht. Liste zum Aktualisieren neu laden."
        )

    def save_model(
        self,
        _request: HttpRequest,
        obj: EditorSkill,
        form: forms.ModelForm[EditorSkill],
        _change: bool,  # noqa: FBT001 - Django übergibt das Flag positional.
    ) -> None:
        if "url" in form.changed_data:
            # Inhalt der alten Adresse nie unter der neuen weiterverwenden.
            obj.name = obj.description = obj.text = obj.sha256 = obj.error = ""
            obj.loaded = None
        obj.requested = timezone.now()
        obj.save()


@admin.register(SourceRepository)
class RepositoryAdmin(SuperuserAdmin[SourceRepository]):
    form = RepositoryForm
    list_display = (
        "domain",
        "provider",
        "project",
        "branch",
        "webroot",
        "enabled",
        "result",
        "access",
        "checked",
    )
    list_select_related = ("domain", "probe")
    actions = ("probe_access", "analyze_project")
    readonly_fields = ("result", "access", "checked", "page_list", "memory_commit")
    filter_horizontal = ("skills",)

    def get_fieldsets(
        self, request: HttpRequest, obj: SourceRepository | None = None
    ) -> "_FieldsetSpec":
        custom = (obj and obj.custom_server) or request.POST.get("endpoint")
        sections: _FieldsetSpec = (
            (None, {"fields": ("domain", "enabled")}),
            (
                "Git-Zugang",
                {
                    "description": "GitHub.com und GitLab.com sind voreingestellt.",
                    "fields": ("provider", "project", "credential", "remove_key")
                    if obj
                    else ("provider", "project", "credential"),
                },
            ),
            (
                "Eigener Git-Server (optional)",
                {"fields": ("endpoint",), "classes": () if custom else ("collapse",)},
            ),
            ("Website-Quellen", {"fields": ("branch", "webroot", "project_type")}),
            ("KI-Profile", {"fields": ("text_profile", "image_profile")}),
            (
                "Projektwissen",
                {
                    "fields": (
                        "skills",
                        "auto_analyze",
                        "instructions",
                        "memory_commit",
                        "memory",
                        "analysis_prompt",
                    )
                },
            ),
            ("Bildkontingente", {"fields": (("images_per_job", "images_per_month"),)}),
        )
        if obj:
            fields = ("result", "access", "checked", "page_list")
            return (*sections, ("Git-Prüfung", {"fields": fields}))
        return sections

    @admin.action(
        description="Projekt analysieren und Memory ersetzen (KI, ggf. kostenpflichtig)",
        permissions=["change"],
    )
    def analyze_project(self, request: HttpRequest, queryset: QuerySet[SourceRepository]) -> None:
        count = enqueue_checks(queryset, analyze=True)
        self.message_user(request, f"{count} Projektanalyse(n) eingereiht.")

    @admin.display(description="Leseprüfung")
    def result(self, obj: SourceRepository) -> str:
        if not hasattr(obj, "probe"):
            return "Ungeprüft"
        kind = obj.probe.project_type
        return f"{kind} · {obj.probe}" if kind else str(obj.probe)

    @admin.display(description="Token-Rechte")
    def access(self, obj: SourceRepository) -> str:
        return (hasattr(obj, "probe") and obj.probe.access_note) or "Ungeprüft"

    @admin.display(description="Geprüft am")
    def checked(self, obj: SourceRepository) -> datetime | None:
        return obj.probe.finished if hasattr(obj, "probe") else None

    @admin.display(description="Seiten im geprüften Commit")
    def page_list(self, obj: SourceRepository) -> str:
        if not hasattr(obj, "probe") or not obj.probe.commit:
            return "—"
        return "\n".join([obj.probe.commit, *sorted(obj.probe.pages)])

    @admin.action(description="Git-Zugriff, Token-Rechte und Seiten prüfen", permissions=["change"])
    def probe_access(self, request: HttpRequest, queryset: QuerySet[SourceRepository]) -> None:
        count = enqueue_checks(queryset)
        self.message_user(
            request, f"{count} Prüfung(en) eingereiht. Liste zum Aktualisieren neu laden."
        )

    def save_model(
        self,
        _request: HttpRequest,
        obj: SourceRepository,
        _form: object,
        _change: bool,  # noqa: FBT001 - Django übergibt das Flag positional.
    ) -> None:
        if obj.pk:
            previous = SourceRepository.objects.select_for_update().get(pk=obj.pk)
            identity = (
                "domain_id",
                "provider",
                "api_endpoint",
                "project",
                "branch",
                "webroot",
                "project_type",
            )
            if any(getattr(previous, key) != getattr(obj, key) for key in identity):
                obj.memory = obj.memory_key = obj.memory_commit = ""
                if previous.domain_id != obj.domain_id:
                    obj.instructions = ""
            else:
                obj.memory_key = previous.memory_key
                obj.memory_commit = previous.memory_commit
        obj.save()
        # Seitenliste und Token-Rechte passen danach immer zur gespeicherten Konfiguration.
        enqueue_checks(SourceRepository.objects.filter(pk=obj.pk))


@admin.register(EditRun)
class RunAdmin(SuperuserAdmin[EditRun]):
    list_display = ("id", "draft", "requested", "state", "calls", "protocol")
    list_display_links = None
    list_select_related = ("draft__domain", "draft__author")

    @admin.display(description="KI-Protokoll")
    def protocol(self, obj: EditRun) -> str:
        url = reverse("portal:editor_trace", args=[obj.draft.domain.uuid, obj.pk])
        return format_html('<a href="{}">JSON herunterladen</a>', url)

    def has_add_permission(self, _request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, _request: HttpRequest, _obj: EditRun | None = None) -> bool:
        return False

    def has_delete_permission(self, _request: HttpRequest, _obj: EditRun | None = None) -> bool:
        return False


@admin.register(ImageUsage)
class UsageAdmin(SuperuserAdmin[ImageUsage]):
    list_display = ("created", "domain", "author", "draft_id", "model", "status", "call_id")
    list_filter = ("domain", "status")
    list_select_related = ("domain", "author")

    def has_add_permission(self, _request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, _request: HttpRequest, _obj: ImageUsage | None = None) -> bool:
        return False

    def has_delete_permission(self, _request: HttpRequest, _obj: ImageUsage | None = None) -> bool:
        return False
