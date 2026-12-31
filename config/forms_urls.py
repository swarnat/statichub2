"""URLs des Formulardienstes auf einem Knoten."""

from django.urls import path

from apps.nodes import gateway

urlpatterns = [
    path("health", gateway.health),
    path("<uuid:site>/<path:rest>", gateway.submit),
]
