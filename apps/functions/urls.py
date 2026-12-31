from django.urls import path

from . import views

urlpatterns = [
    path("internal/functions/<path:rest>", views.production, name="functions_production"),
    path("internal/node-functions/queue/key", views.queue_key, name="functions_queue_key"),
    path("internal/node-functions/queue/entries", views.queue_entry, name="functions_queue_entry"),
    path(
        "internal/node-functions/<uuid:domain_uuid>/<path:rest>",
        views.from_node,
        name="functions_node",
    ),
]
