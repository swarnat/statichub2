"""Formulare für den zweiten Schritt des Funktionsassistenten."""

from typing import Any

from django import forms
from django.core.validators import DomainNameValidator
from django.http import QueryDict

from apps.domains.models import Domain
from apps.functions.models import Environment, FunctionEndpoint
from apps.functions.registry import Field, FunctionType


class NamesField(forms.CharField):
    def prepare_value(self, value: Any) -> Any:
        return ", ".join(value) if isinstance(value, list) else value

    def clean(self, value: Any) -> list[str]:
        names = [
            item.strip()
            for item in super().clean(value).replace("\n", ",").split(",")
            if item.strip()
        ]
        self.validate(names)
        return names


class ParametersField(forms.CharField):
    def prepare_value(self, value: Any) -> Any:
        if isinstance(value, dict):
            return "\n".join(f"{key}={item}" for key, item in value.items())
        return value

    def clean(self, value: Any) -> dict[str, str]:
        result = {}
        for line in super().clean(value).splitlines():
            key, separator, item = line.partition("=")
            key = key.strip()
            if not key or not separator or key in result:
                raise forms.ValidationError(
                    "Je Zeile einen eindeutigen Namen mit Wert angeben, z. B. lang=de."
                )
            result[key] = item.strip()
        return result


def _field(spec: Field, domain: Domain) -> forms.Field:
    if spec.name == "profile":
        return forms.ChoiceField(
            choices=[
                ("", "Profil wählen"),
                *(
                    (p.name, f"{p.name} · {p.sender}")
                    for p in domain.delivery_profiles.filter(enabled=True)
                ),
            ]
        )
    if spec.name == "token_secret":
        secrets = domain.secrets.filter(enabled=True, environment=Environment.PRODUCTION)
        return forms.ChoiceField(choices=[("", "Ohne Token"), *((s.name, s.name) for s in secrets)])
    return _value_field(spec)


def _value_field(spec: Field) -> forms.Field:
    if spec.kind == "int":
        return forms.IntegerField(min_value=spec.minimum, max_value=spec.maximum)
    if spec.kind == "list_str":
        return NamesField(help_text="Namen mit Komma trennen, z. B. name, email, message.")
    if spec.kind == "dict_str":
        return ParametersField(
            widget=forms.Textarea(attrs={"rows": 3}), help_text="Pro Zeile ein Paar, z. B. lang=de."
        )
    if spec.kind == "json":
        return forms.JSONField(
            widget=forms.Textarea(attrs={"rows": 3}),
            help_text='Optionales JSON-Objekt, z. B. {"preis": 0}. Hat Vorrang vor dem Testdienst.',
        )
    if spec.kind == "url":
        return forms.URLField(assume_scheme="https", max_length=spec.max_length)
    return forms.CharField(max_length=spec.max_length)


class EndpointForm(forms.Form):
    access = forms.ChoiceField(
        label="Zugriff", choices=FunctionEndpoint.Access.choices, initial="same_origin"
    )
    rate_limit = forms.IntegerField(
        label="Anfragen je Minute und Besucher", initial=10, min_value=1, max_value=600
    )
    max_body = forms.IntegerField(
        label="Maximale Anfragegröße in Byte", initial=65536, min_value=100, max_value=1048576
    )
    enabled = forms.BooleanField(
        label="In der nächsten Revision aktivieren", required=False, initial=True
    )

    def __init__(
        self,
        domain: Domain,
        kind: FunctionType,
        endpoint: FunctionEndpoint | None,
        data: QueryDict | None = None,
    ) -> None:
        initial = {}
        if endpoint:
            initial = dict(
                endpoint.config,
                access=endpoint.access,
                rate_limit=endpoint.rate_limit_per_minute,
                max_body=endpoint.max_body_bytes,
                enabled=endpoint.enabled,
            )
        super().__init__(data, initial=initial)
        self.kind = kind
        self.endpoint = endpoint
        for spec in kind.config_fields:
            field = _field(spec, domain)
            field.label = spec.help or spec.name
            field.required = spec.required
            field.widget.is_required = spec.required
            self.fields[spec.name] = field
        self.order_fields([spec.name for spec in kind.config_fields])

    def clean_preview_response(self) -> Any:
        value = self.cleaned_data["preview_response"]
        if value is not None and not isinstance(value, dict):
            raise forms.ValidationError("Bitte ein JSON-Objekt eingeben.")
        return value

    def configuration(self) -> dict[str, Any]:
        return {
            f.name: self.cleaned_data[f.name]
            for f in self.kind.config_fields
            if self.cleaned_data[f.name] not in ("", None, [])
        }


class ProviderForm(forms.Form):
    name = forms.RegexField(
        r"^[a-z][a-z0-9_]{0,39}$",
        label="Providername",
        help_text="Mit einem Kleinbuchstaben beginnen, danach auch Ziffern und _ erlaubt.",
    )
    host = forms.CharField(
        label="SMTP-Server", max_length=253, validators=[DomainNameValidator(accept_idna=False)]
    )
    port = forms.TypedChoiceField(
        label="Verschlüsselung und Port",
        choices=[(587, "STARTTLS · 587"), (465, "TLS · 465")],
        coerce=int,
    )
    username = forms.CharField(
        label="SMTP-Benutzername",
        max_length=254,
        widget=forms.PasswordInput(attrs={"autocomplete": "off"}),
    )
    password = forms.CharField(
        label="SMTP-Passwort",
        max_length=1024,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean(self) -> dict[str, Any]:
        for field in ("username", "password"):
            value = self.cleaned_data.get(field, "")
            if value and (not value.isascii() or not value.isprintable()):
                self.add_error(field, "Nur druckbare ASCII-Zeichen verwenden.")
        return self.cleaned_data
