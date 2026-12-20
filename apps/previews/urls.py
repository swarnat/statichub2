"""URL-Konfiguration für Draft-Hosts. Enthält weder Portal noch Admin."""

from django.urls import re_path

from . import views

urlpatterns = [
    re_path(r"^(?P<rest>api/.*)$", views.api, name="preview_api"),
    re_path(r"^(?P<path>.*)$", views.serve, name="preview_serve"),
]
