"""Formulare des Portals."""

from typing import ClassVar

from django import forms
from django.contrib.auth.models import User

from apps.domains.models import Domain, DomainMembership


class DomainCreateForm(forms.ModelForm[Domain]):
    class Meta:
        model = Domain
        fields = ("hostname", "mode")
        labels: ClassVar[dict[str, str]] = {
            "hostname": "Hostname der Produktionsdomain",
            "mode": "Veröffentlichung",
        }
        help_texts: ClassVar[dict[str, str]] = {
            "hostname": "Zum Beispiel verein.example.de, ohne https:// und ohne Pfad."
        }


class DomainSettingsForm(forms.ModelForm[Domain]):
    class Meta:
        model = Domain
        fields = ("mode",)
        labels: ClassVar[dict[str, str]] = {"mode": "Veröffentlichung"}


class TokenForm(forms.Form):
    name = forms.CharField(label="Bezeichnung", max_length=100, help_text="Zum Beispiel GitLab CI")


class MemberAddForm(forms.ModelForm[DomainMembership]):
    user = forms.ModelChoiceField(User.objects.none(), label="Benutzer")

    class Meta:
        model = DomainMembership
        fields = ("user", "can_review", "can_view_stats", "can_configure_functions")

    def __init__(self, *args: object, domain: Domain, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.domain = domain
        self.fields["user"].queryset = (  # type: ignore[attr-defined]
            User.objects.filter(is_active=True)
            .exclude(domain_memberships__domain=domain)
            .order_by("username")
        )

    def save(self, commit: bool = True) -> DomainMembership:  # noqa: FBT001, FBT002
        self.instance.domain = self.domain
        return super().save(commit=commit)


class MemberUpdateForm(forms.ModelForm[DomainMembership]):
    class Meta:
        model = DomainMembership
        fields = ("can_review", "can_view_stats", "can_configure_functions")
