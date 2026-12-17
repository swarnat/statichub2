"""Admin: Revisionen und Audit nur lesend."""

from django.contrib import admin
from django.http import HttpRequest

from .models import ReleaseEvent, Revision


class ReadOnlyAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    def has_add_permission(self, _request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, _request: HttpRequest, _obj: object = None) -> bool:
        return False

    def has_delete_permission(self, _request: HttpRequest, _obj: object = None) -> bool:
        return False


@admin.register(Revision)
class RevisionAdmin(ReadOnlyAdmin):
    list_display = ("domain", "number", "uuid", "git_commit", "file_count", "created_at")
    list_filter = ("domain",)


@admin.register(ReleaseEvent)
class ReleaseEventAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "domain", "action", "revision", "previous_revision")
    list_filter = ("domain", "action")
