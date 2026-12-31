from django.urls import path

from . import views

urlpatterns = [
    path("internal/functions/<path:rest>", views.production, name="functions_production"),
    path(
        "internal/node-functions/<uuid:domain_uuid>/<path:rest>",
        views.from_node,
        name="functions_node",
    ),
]
