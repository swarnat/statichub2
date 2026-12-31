"""URLs des Sync-Dienstes. Portal, Admin und API gibt es dort nicht."""

from django.urls import path

from apps.nodes import sync_views as views

urlpatterns = [
    path("node/v1/state", views.state),
    path("node/v1/sites/<uuid:domain_uuid>/artifacts/<str:artifact>", views.manifest),
    path("node/v1/sites/<uuid:domain_uuid>/artifacts/<str:artifact>/file", views.file),
    path("node/v1/sites/<uuid:domain_uuid>/certificate", views.certificate),
    path("node/v1/report", views.report),
]
