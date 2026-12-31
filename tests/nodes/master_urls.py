"""Eingang des Masters im VPN. Den Pfadwechsel übernimmt sonst Caddy."""

from django.urls import path

from apps.functions import views
from apps.stats import nodelog
from config import node_urls

urlpatterns = [
    *node_urls.urlpatterns,
    path("node/functions/logs", nodelog.receive),
    path("node/functions/queue/key", views.queue_key),
    path("node/functions/queue/entries", views.queue_entry),
    path("node/functions/<uuid:domain_uuid>/<path:rest>", views.from_node),
]
