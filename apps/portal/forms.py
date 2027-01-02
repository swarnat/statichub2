"""Formulare des Portals."""

from datetime import date, timedelta
from typing import Any, ClassVar

from django import forms
from django.conf import settings
from django.contrib.auth.models import User

from apps.domains.access import MAX_PASSWORD_BYTES, is_username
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
    access_password = forms.CharField(
        label="Passwort",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not settings.FEATURES.statistics:
            self.fields.pop("loglynx_enabled")
        if self.instance.access_password_hash:
            self.fields["access_password"].help_text = "Leer lassen, um es beizubehalten."

    def clean_access_username(self) -> str:
        name: str = self.cleaned_data["access_username"]
        if name == "import":
            raise forms.ValidationError("Dieser Name ist nicht möglich.")
        if name and not is_username(name):
            raise forms.ValidationError(
                "Erlaubt sind Buchstaben ohne Umlaute, Ziffern und die Zeichen . _ @ + -"
            )
        return name

    def clean_access_password(self) -> str:
        password: str = self.cleaned_data["access_password"]
        if len(password.encode()) > MAX_PASSWORD_BYTES:
            raise forms.ValidationError(f"Höchstens {MAX_PASSWORD_BYTES} Zeichen, Umlaute doppelt.")
        if not password.isprintable():
            raise forms.ValidationError("Steuerzeichen sind nicht erlaubt.")
        return password

    def clean(self) -> dict[str, Any]:
        data = super().clean() or self.cleaned_data
        if data.get("access_enabled"):
            # Bereits beanstandete Felder nicht zusätzlich als fehlend melden.
            if "access_username" in data and not data["access_username"]:
                self.add_error("access_username", "Für den Schutz ist ein Benutzername nötig.")
            missing = "access_password" in data and not data["access_password"]
            if missing and not self.instance.access_password_hash:
                self.add_error("access_password", "Für den Schutz ist ein Passwort nötig.")
        return data

    def _post_clean(self) -> None:
        # Vor der Prüfung des Modells, denn die Datenbank verlangt zum Schutz ein Passwort.
        if password := self.cleaned_data.get("access_password"):
            self.instance.set_access_password(password)
        super()._post_clean()  # type: ignore[misc]

    class Meta:
        model = Domain
        fields = (
            "mode",
            "certificate_enabled",
            "access_enabled",
            "access_username",
            "loglynx_enabled",
        )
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


class StatsRangeForm(forms.Form):
    """Freier Zeitraum der Statistik, beide Tage eingeschlossen."""

    start = forms.DateField(label="Von", widget=forms.DateInput({"type": "date"}, "%Y-%m-%d"))
    end = forms.DateField(label="Bis", widget=forms.DateInput({"type": "date"}, "%Y-%m-%d"))

    def __init__(self, *args: Any, today: date, max_days: int, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.today = today
        self.first = today - timedelta(days=max_days - 1)
        for field in self.fields.values():
            field.widget.attrs.update(min=self.first.isoformat(), max=today.isoformat())

    def clean(self) -> dict[str, Any]:
        data = super().clean() or self.cleaned_data
        start, end = data.get("start"), data.get("end")
        if start and end:
            if start > end:
                raise forms.ValidationError("Das Ende liegt vor dem Anfang.")
            if start < self.first or end > self.today:
                raise forms.ValidationError(
                    f"Auswählbar ist {self.first:%d.%m.%Y} bis {self.today:%d.%m.%Y}."
                )
        return data
