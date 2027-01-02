"""Haupt-URL-Konfiguration."""

from django.contrib import admin
from django.urls import include, path

from apps.core.login import AdminLoginForm
from apps.stats import nodelog

admin.site.login_form = AdminLoginForm

urlpatterns = [
    path("internal/node-functions/logs", nodelog.receive),
    path("admin/", admin.site.urls),
    path("", include("apps.core.urls")),
    path("", include("apps.ops.urls")),
    path("", include("apps.functions.urls")),
    path("", include("apps.portal.urls")),
    path("", include("apps.releases.urls")),
]
