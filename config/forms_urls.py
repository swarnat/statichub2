"""URLs des Formulardienstes auf einem Knoten."""

from django.urls import path

from apps.nodes import gateway

urlpatterns = [
    path("<uuid:site>/<path:rest>", gateway.submit),
]
