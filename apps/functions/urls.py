from django.urls import path

from . import views

urlpatterns = [
    path("internal/functions/<path:rest>", views.production, name="functions_production"),
]
