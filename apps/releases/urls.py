"""URLs der Deploy-API."""

from django.urls import path

from . import views

urlpatterns = [path("api/v1/deployments/", views.create_deployment, name="deployments")]
