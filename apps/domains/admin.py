"""Admin-Registrierung. Tokens werden nur über Dienstfunktionen erzeugt."""

from django.conf import settings
from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from .models import DeployToken, Domain, DomainMembership


class MembershipInline(admin.TabularInline[DomainMembership, Domain]):
    model = DomainMembership
    extra = 0
    exclude = settings.FEATURES.hidden_permissions


@admin.register(Domain)
class DomainAdmin(admin.ModelAdmin[Domain]):
    # Den Passwortschutz ändert nur das Portal, dort werden die Zugangsdaten geprüft.
    exclude = ("access_enabled", "access_username") + (
        () if settings.FEATURES.statistics else ("loglynx_enabled",)
    )
    list_display = ("hostname", "uuid", "mode", "certificate_enabled", "draft_label") + (
        ("loglynx_enabled",) if settings.FEATURES.statistics else ()
    )
    readonly_fields = ("uuid", "draft_label")
    inlines = (MembershipInline,)


@admin.register(DeployToken)
class DeployTokenAdmin(admin.ModelAdmin[DeployToken]):
    list_display = ("name", "domain", "lookup_prefix", "created_at", "revoked_at", "last_used_at")
    readonly_fields = (
        "domain",
        "name",
        "lookup_prefix",
        "created_at",
        "created_by",
        "last_used_at",
    )
    actions = ("revoke_tokens",)

    def has_add_permission(self, _request: HttpRequest) -> bool:
        return False

    @admin.action(description="Ausgewählte Tokens widerrufen")
    def revoke_tokens(self, _request: HttpRequest, queryset: QuerySet[DeployToken]) -> None:
        for token in queryset:
            token.revoke()
