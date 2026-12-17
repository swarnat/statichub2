"""Interne URLs."""

from django.urls import path

from . import views

urlpatterns = [path("internal/tls/ask", views.tls_ask, name="tls_ask")]
