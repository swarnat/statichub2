"""Auslieferungsknoten: Zugänge und Status, nur für Plattform-Admins."""

from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.nodes.models import Node

from .forms import NodeForm
from .views import _require_admin, is_htmx, portal_view

_STATUS = {
    "current": ("aktuell", "live"),
    "syncing": ("gleicht ab", "draft"),
    "problem": ("Fehler", "failed"),
    "offline": ("nicht erreichbar", "failed"),
    "new": ("noch nie verbunden", "old"),
    "revoked": ("widerrufen", "old"),
}


def _page(request: HttpRequest, form: NodeForm, **extra: Any) -> HttpResponse:
    rows = [(node, *_STATUS[node.status]) for node in Node.objects.all()]
    template = "portal/_nodes.html" if is_htmx(request) else "portal/nodes.html"
    response = render(request, template, {"rows": rows, "form": form, **extra})
    response["Cache-Control"] = "no-store"
    return response


@portal_view
@require_http_methods(["GET", "POST"])
def nodes(request: HttpRequest) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    if request.method != "POST":
        return _page(request, NodeForm())
    form = NodeForm(request.POST)
    if not form.is_valid():
        return _page(request, form)
    # Der Klartext wird nur in dieser Antwort gezeigt und nirgends gespeichert.
    _node, plaintext = Node.issue(form.cleaned_data["name"], request.user)  # type: ignore[arg-type]
    return _page(request, NodeForm(), new_token=plaintext)


@portal_view
@require_POST
def node_revoke(request: HttpRequest, pk: int) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    node = get_object_or_404(Node, pk=pk)
    node.revoke()
    messages.success(request, f"Der Zugang von „{node.name}“ wurde widerrufen.")
    return _page(request, NodeForm()) if is_htmx(request) else redirect("portal:nodes")
