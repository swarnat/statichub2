"""Formulare des Portals."""

from datetime import timedelta
from typing import Any, ClassVar

from django import forms
from django.conf import settings
from django.contrib.auth.models import User

from apps.domains.models import Domain, DomainMembership

_CERTIFICATE_LABEL = "HTTPS-Zertifikat anfordern"
_CERTIFICATE_HELP = (
    "Ausschalten, solange die Domain noch auf einen anderen Server zeigt. "
    "Nach der DNS-Umstellung wieder einschalten, sonst warnen Browser vor der Website."
)


class DomainCreateForm(forms.ModelForm[Domain]):
    class Meta:
        model = Domain
        fields = ("hostname", "mode", "certificate_enabled")
        labels: ClassVar[dict[str, str]] = {
            "hostname": "Hostname der Produktionsdomain",
            "mode": "Veröffentlichung",
            "certificate_enabled": _CERTIFICATE_LABEL,
        }
        help_texts: ClassVar[dict[str, str]] = {
            "hostname": "Zum Beispiel verein.example.de, ohne https:// und ohne Pfad.",
            "certificate_enabled": _CERTIFICATE_HELP,
        }


class DomainSettingsForm(forms.ModelForm[Domain]):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not settings.FEATURES.statistics:
            self.fields.pop("loglynx_enabled")

    class Meta:
        model = Domain
        fields = ("mode", "certificate_enabled", "loglynx_enabled")
        labels: ClassVar[dict[str, str]] = {
            "mode": "Veröffentlichung",
            "certificate_enabled": _CERTIFICATE_LABEL,
            "loglynx_enabled": "Zugriffe für die Statistik erfassen",
        }
        help_texts: ClassVar[dict[str, str]] = {"certificate_enabled": _CERTIFICATE_HELP}


class NodeForm(forms.Form):
    name = forms.CharField(label="Bezeichnung", max_length=100, help_text="Zum Beispiel fra-1")


class TokenForm(forms.Form):
    name = forms.CharField(label="Bezeichnung", max_length=100, help_text="Zum Beispiel GitLab CI")


class MembershipForm(forms.ModelForm[DomainMembership]):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for field in settings.FEATURES.hidden_permissions:
            self.fields.pop(field)


class MemberAddForm(MembershipForm):
    user = forms.ModelChoiceField(User.objects.none(), label="Benutzer")

    class Meta:
        model = DomainMembership
        fields = (
            "user",
            "can_review",
            "can_view_stats",
            "can_configure_functions",
            "can_edit_source",
            "can_publish_source",
        )

    def __init__(self, *args: object, domain: Domain, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.domain = domain
        self.fields["user"].queryset = (  # type: ignore[attr-defined]
            User.objects.filter(is_active=True)
            .exclude(domain_memberships__domain=domain)
            .order_by("username")
        )

    def save(self, commit: bool = True) -> DomainMembership:  # noqa: FBT001, FBT002
        self.instance.domain = self.domain
        return super().save(commit=commit)


class MemberUpdateForm(MembershipForm):
    class Meta:
        model = DomainMembership
        fields = (
            "can_review",
            "can_view_stats",
            "can_configure_functions",
            "can_edit_source",
            "can_publish_source",
        )


class ShareLinkForm(forms.Form):
    label = forms.CharField(label="Bezeichnung", max_length=100, initial="Review")
    ttl = forms.ChoiceField(
        label="Gültig für",
        choices=[
            ("1h", "1 Stunde"),
            ("24h", "24 Stunden"),
            ("7d", "7 Tage"),
            ("30d", "30 Tage"),
            ("unlimited", "Unbegrenzt"),
        ],
        initial="24h",
    )

    TTLS: ClassVar[dict[str, timedelta | None]] = {
        "1h": timedelta(hours=1),
        "24h": timedelta(hours=24),
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
        "unlimited": None,
    }

    def ttl_delta(self) -> timedelta | None:
        return self.TTLS[self.cleaned_data["ttl"]]
