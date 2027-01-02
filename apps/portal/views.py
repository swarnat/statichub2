"""Portal-Ansichten. Jede Ansicht prüft Rechte serverseitig am Domain-Objekt."""

import json
import uuid
from collections.abc import Callable
from io import BytesIO
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import QuerySet
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.domains.permissions import DomainPermission, has_domain_permission, visible_domains
from apps.editor.forms import DraftForm
from apps.editor.generation import enqueue_image, remaining
from apps.editor.media import MAX_REFERENCES, update_media
from apps.editor.models import (
    EditCheckpoint,
    EditDraft,
    EditMedia,
    EditReview,
    EditRun,
    EditShot,
    Publication,
    RepositoryCheck,
    SourceRepository,
)
from apps.editor.runs import PARTIAL, allowance, reply, require_budget, retry_run, start_run
from apps.editor.trace import available, export, steps
from apps.functions.registry import get_type
from apps.ops import caddy
from apps.ops.logformat import OPT_IN_PATH, OPT_OUT_PATH
from apps.previews import access
from apps.previews.models import ShareLink
from apps.previews.services import create_link, renew_password, revoke_link
from apps.releases import configuration
from apps.releases.errors import MissingPrerequisitesError, ReleaseError
from apps.releases.models import DataSchedule, ReleaseEvent, Revision, RevisionReport
from apps.releases.services import PUBLICATIONS, approve_draft, discard_draft, rollback_revision
from apps.reviews import services as review_services
from apps.reviews.models import ReviewJob, ReviewPage, ReviewShot

from .feedback import report
from .forms import (
    DomainCreateForm,
    DomainSettingsForm,
    MemberAddForm,
    MemberUpdateForm,
    ShareLinkForm,
    StatsRangeForm,
    TokenForm,
)
from .function_forms import EndpointForm, ProviderForm

_PAGE_SIZE = 25
_PERIOD_LABELS = {"24h": "24 Stunden", "7d": "7 Tage", "30d": "30 Tage"}
_PRIVATE_CACHE_CONTROL = "private, no-store"


View = Callable[..., HttpResponseBase]


def portal_view(func: View) -> View:
    """Login erforderlich, und Antworten hängen vom Header `HX-Request` ab."""
    return login_required(vary_on_headers("HX-Request", "HX-History-Restore-Request")(func))


def is_htmx(request: HttpRequest) -> bool:
    # Beim Zurückgehen ersetzt HTMX die ganze Seite und braucht deshalb auch die Seitenleiste.
    return (
        request.headers.get("HX-Request") == "true"
        and request.headers.get("HX-History-Restore-Request") != "true"
    )


def _require_admin(user: User) -> None:
    if not user.is_superuser:
        raise PermissionDenied


def _domain_for(request: HttpRequest, domain_uuid: uuid.UUID) -> Domain:
    """Domain nur liefern, wenn der Benutzer sie sehen darf. Sonst 404, ohne Hinweis."""
    user: User = request.user  # type: ignore[assignment]
    domain = visible_domains(user).filter(uuid=domain_uuid).first()
    if domain is None:
        raise Http404
    return domain


def _cover(domain: Domain) -> ReviewShot | None:
    """Startseite des aktuellen Entwurfs aus dem visuellen Review, falls schon aufgenommen."""
    return (
        ReviewShot.objects.filter(
            page__job__domain=domain,
            page__job__draft_id=domain.draft_revision_id,
            page__url="/",
            device="desktop",
        )
        .exclude(draft_path="")
        .order_by("-pk")
        .first()
    )


def _tab(
    request: HttpRequest, domain: Domain, tab: str, template: str, context: dict[str, Any]
) -> HttpResponse:
    """Rendert einen Tab: als Fragment bei HTMX, sonst als vollständige Seite."""
    user: User = request.user  # type: ignore[assignment]
    context = {
        **context,
        "domain": domain,
        "tab": tab,
        "tab_template": template,
        "is_admin": user.is_superuser,
        "visual_review": settings.FEATURES.review,
        # Nur ein Klick in der Seitenleiste wechselt den Bereich. Statusabfragen lassen sie stehen.
        "nav_oob": is_htmx(request) and request.headers.get("HX-Trigger", "").startswith("nav-"),
        "can_review": has_domain_permission(user, domain, DomainPermission.REVIEW),
        "can_functions": has_domain_permission(user, domain, DomainPermission.FUNCTIONS),
        "can_stats": has_domain_permission(user, domain, DomainPermission.STATS),
        "can_edit": has_domain_permission(user, domain, DomainPermission.EDIT_SOURCE)
        and SourceRepository.objects.filter(domain=domain, enabled=True).exists(),
    }
    # Unter „Revisionen“ gehören die Zugangsdaten zur Karte des Entwurfs, in der Vorschau auch
    # zum Live-Stand.
    shown = domain.draft_revision_id or (tab == "preview" and domain.live_revision_id)
    if tab in {"revisions", "preview"} and context["can_review"] and shown:
        context.update(
            preview_credentials=access.credentials(domain),
            preview_address=access.address(domain),
            live_address=access.live_address(domain),
            cover=_cover(domain) if settings.FEATURES.review else None,
            no_store=True,
        )
    page = template if is_htmx(request) else "portal/domain.html"
    response = render(request, page, context)
    if context.get("no_store"):
        response["Cache-Control"] = "no-store"
    return response


def _done(request: HttpRequest, domain: Domain, tab: str) -> HttpResponse:
    """Nach erfolgreicher Aktion: Fragment bei HTMX, sonst Redirect (Post/Redirect/Get)."""
    if is_htmx(request):
        # Die Aktion kann Entwurf und Live-Stand gewechselt haben.
        domain.refresh_from_db()
        return _render_tab(request, domain, tab)
    return redirect(f"portal:{tab}", domain_uuid=domain.uuid)


@portal_view
def dashboard(request: HttpRequest) -> HttpResponse:
    domains = (
        visible_domains(request.user)
        .select_related("live_revision", "draft_revision")
        .order_by("hostname")
    )
    return render(
        request,
        "portal/dashboard.html",
        {
            "domains": domains,
            "is_admin": request.user.is_superuser,
        },
    )


@portal_view
@require_http_methods(["GET", "POST"])
def domain_create(request: HttpRequest) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    form = DomainCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        domain = form.save()
        messages.success(request, f"Domain {domain.hostname} wurde angelegt.")
        return redirect("portal:revisions", domain_uuid=domain.uuid)
    return render(request, "portal/domain_form.html", {"form": form})


def _revision_states(domain: Domain, revisions: list[Revision]) -> list[tuple[Revision, str]]:
    ids = [r.pk for r in revisions]
    was_live = set(
        ReleaseEvent.objects.filter(
            domain=domain, revision_id__in=ids, action__in=PUBLICATIONS
        ).values_list("revision_id", flat=True)
    )
    discarded = set(
        ReleaseEvent.objects.filter(
            domain=domain, revision_id__in=ids, action=ReleaseEvent.Action.DISCARDED
        ).values_list("revision_id", flat=True)
    )
    rows = []
    for rev in revisions:
        if rev.pk == domain.live_revision_id:
            state = "live"
        elif rev.pk == domain.draft_revision_id:
            state = "draft"
        elif rev.pk in was_live:
            state = "früher live"
        elif rev.pk in discarded:
            state = "verworfen"
        else:
            state = "ersetzt"
        rows.append((rev, state))
    return rows


def _revisions_context(request: HttpRequest, domain: Domain) -> dict[str, Any]:
    domain = Domain.objects.select_related("live_revision", "draft_revision").get(pk=domain.pk)
    qs: QuerySet[Revision] = (
        Revision.objects.filter(domain=domain).order_by("-number").defer("source_data")
    )
    page = Paginator(qs, _PAGE_SIZE).get_page(request.GET.get("page"))
    shown = list(page.object_list)
    # Die nächstältere Revision steht unter Umständen erst auf der folgenden Seite.
    older = [*shown[1:], qs.filter(number__lt=shown[-1].number).first()] if shown else []
    rows = [
        (rev, state, rev.file_count - before.file_count if before else None)
        for (rev, state), before in zip(_revision_states(domain, shown), older, strict=True)
    ]
    events = (
        ReleaseEvent.objects.filter(domain=domain)
        .select_related("revision", "previous_revision", "actor_user", "actor_token")
        .defer("revision__source_data", "previous_revision__source_data")[:15]
    )
    return {
        "domain": domain,
        "page": page,
        "rows": rows,
        "rollback_possible": any(state == "früher live" for _rev, state, _delta in rows),
        "events": events,
        "schedule": DataSchedule.objects.filter(domain=domain).first(),
        "hugo_enabled": settings.FEATURES.hugo,
    }


def _render_tab(request: HttpRequest, domain: Domain, tab: str, **extra: Any) -> HttpResponse:
    """Rendert einen Tab mit frisch berechnetem Kontext."""
    builders: dict[str, Callable[[], dict[str, Any]]] = {
        "revisions": lambda: _revisions_context(request, domain),
        "tokens": lambda: _tokens_context(domain),
        "members": lambda: _members_context(domain),
        "settings": lambda: {"form": DomainSettingsForm(instance=domain)},
        "preview": lambda: _preview_context(domain),
        "review": lambda: _review_context(request, domain),
        "functions": lambda: _functions_context(domain),
        "stats": lambda: _stats_context(request, domain),
    }
    context = {**builders[tab](), **extra}
    return _tab(request, domain, tab, f"portal/tabs/{tab}.html", context)


@portal_view
def revisions(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    return _render_tab(request, _domain_for(request, domain_uuid), "revisions")


@portal_view
@require_POST
def rollback(
    request: HttpRequest, domain_uuid: uuid.UUID, revision_uuid: uuid.UUID
) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    revision = get_object_or_404(Revision, uuid=revision_uuid, domain=domain)
    try:
        rollback_revision(
            request.user,  # type: ignore[arg-type]
            domain,
            revision,
            allow_missing=request.POST.get("allow_missing") == "1",
        )
    except MissingPrerequisitesError as exc:
        report(
            request,
            exc,
            f"{exc} Zum Aktivieren trotzdem die Option „Fehlende Voraussetzungen ignorieren“ "
            "setzen und erneut ausführen.",
        )
    except ReleaseError as exc:
        report(request, exc)
    else:
        messages.success(request, f"Revision {revision.number} ist jetzt live.")
    return _done(request, domain, "revisions")


def _tokens_context(domain: Domain, **extra: Any) -> dict[str, Any]:
    return {"tokens": domain.tokens.order_by("-created_at"), "form": TokenForm(), **extra}


@portal_view
@require_http_methods(["GET", "POST"])
def tokens(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    domain = _domain_for(request, domain_uuid)
    if request.method != "POST":
        return _render_tab(request, domain, "tokens")
    form = TokenForm(request.POST)
    if not form.is_valid():
        return _render_tab(request, domain, "tokens", form=form)
    _token, plaintext = DeployToken.issue(domain, form.cleaned_data["name"], request.user)  # type: ignore[arg-type]
    # Der Klartext wird nur in dieser Antwort gezeigt und nirgends gespeichert.
    return _render_tab(request, domain, "tokens", new_token=plaintext, no_store=True)


@portal_view
@require_POST
def token_revoke(request: HttpRequest, domain_uuid: uuid.UUID, token_id: int) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    domain = _domain_for(request, domain_uuid)
    token = get_object_or_404(DeployToken, pk=token_id, domain=domain)
    token.revoke()
    messages.success(request, f"Token „{token.name}“ wurde widerrufen.")
    return _done(request, domain, "tokens")


@portal_view
@require_POST
def token_rotate(request: HttpRequest, domain_uuid: uuid.UUID, token_id: int) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    domain = _domain_for(request, domain_uuid)
    token = get_object_or_404(DeployToken, pk=token_id, domain=domain, revoked_at__isnull=True)
    _new, plaintext = token.rotate(request.user)  # type: ignore[arg-type]
    return _render_tab(request, domain, "tokens", new_token=plaintext, no_store=True)


def _members_context(domain: Domain) -> dict[str, Any]:
    rows = [
        (m, MemberUpdateForm(instance=m, prefix=f"m{m.pk}"))
        for m in domain.memberships.select_related("user").order_by("user__username")
    ]
    return {"rows": rows, "add_form": MemberAddForm(domain=domain)}


@portal_view
@require_http_methods(["GET", "POST"])
def members(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    domain = _domain_for(request, domain_uuid)
    if request.method != "POST":
        return _render_tab(request, domain, "members")
    form = MemberAddForm(request.POST, domain=domain)
    if not form.is_valid():
        return _render_tab(request, domain, "members", add_form=form)
    member = form.save()
    messages.success(request, f"{member.user} wurde hinzugefügt.")
    return _done(request, domain, "members")


@portal_view
@require_POST
def member_update(request: HttpRequest, domain_uuid: uuid.UUID, membership_id: int) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    domain = _domain_for(request, domain_uuid)
    member = get_object_or_404(DomainMembership, pk=membership_id, domain=domain)
    form = MemberUpdateForm(request.POST, instance=member, prefix=f"m{member.pk}")
    if form.is_valid():
        form.save()
        messages.success(request, f"Rechte von {member.user} wurden gespeichert.")
    return _done(request, domain, "members")


@portal_view
@require_POST
def member_remove(request: HttpRequest, domain_uuid: uuid.UUID, membership_id: int) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    domain = _domain_for(request, domain_uuid)
    member = get_object_or_404(DomainMembership, pk=membership_id, domain=domain)
    member.delete()
    messages.success(request, f"{member.user} wurde entfernt.")
    return _done(request, domain, "members")


@portal_view
@require_http_methods(["GET", "POST"])
def settings_view(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    _require_admin(request.user)  # type: ignore[arg-type]
    domain = _domain_for(request, domain_uuid)
    if request.method != "POST":
        return _render_tab(request, domain, "settings")
    form = DomainSettingsForm(request.POST, instance=domain)
    if not form.is_valid():
        # Die Prüfung hat die Eingaben schon übernommen, der Kopf zeigt den gespeicherten Stand.
        return _render_tab(request, _domain_for(request, domain_uuid), "settings", form=form)
    form.save()
    if settings.CADDY_AUTO_SYNC and not caddy.is_applied():
        messages.error(
            request,
            "Die Einstellungen sind gespeichert, Caddy hat sie aber nicht übernommen. "
            "Ein neuer Passwortschutz wirkt noch nicht. Die Ursache steht im Log von Django.",
        )
    else:
        messages.success(request, "Einstellungen wurden gespeichert.")
    return _done(request, domain, "settings")


def _require_review(user: User, domain: Domain) -> None:
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied


def _shared_origin(canonical: list[dict[str, Any]]) -> str:
    """Zeigen alle Canonical-URLs auf dieselbe Website, genügt in der Liste der Pfad."""
    parts = [urlsplit(entry["url"]) for entry in canonical]
    origins = {f"{part.scheme}://{part.netloc}" for part in parts}
    if len(origins) != 1:
        return ""
    for entry, part in zip(canonical, parts, strict=True):
        entry["target"] = urlunsplit(("", "", part.path or "/", part.query, part.fragment))
    return origins.pop()


def _preview_context(domain: Domain) -> dict[str, Any]:
    domain = Domain.objects.select_related("draft_revision", "live_revision").get(pk=domain.pk)
    report = None
    if domain.draft_revision is not None:
        stored = RevisionReport.objects.filter(revision=domain.draft_revision).first()
        if stored:
            # Auch Berichte früherer Uploads können identische Canonical- und OG-Ziele enthalten.
            unique = {(c["page"], c["url"]): c for c in stored.data.get("canonical", [])}
            report = {**stored.data, "canonical": list(unique.values())}
            report["canonical_origin"] = _shared_origin(report["canonical"])
    links = [
        (link, link.status())
        for link in ShareLink.objects.filter(domain=domain, lookup_prefix__startswith="pg_")
    ]
    # Gültige Zugänge immer vollständig zeigen, sonst wären ältere nicht mehr widerrufbar.
    active = [entry for entry in links if entry[1] == "ok"]
    ended = [entry for entry in links if entry[1] != "ok"][:20]
    return {
        "domain": domain,
        "draft": domain.draft_revision,
        "baseline": domain.live_revision,
        "report": report,
        "links": active + ended,
        "preview_address": access.address(domain),
        "live_address": access.live_address(domain),
        "link_form": ShareLinkForm(),
    }


@portal_view
def preview(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    return _render_tab(request, domain, "preview")


@portal_view
@require_POST
def share_create(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    form = ShareLinkForm(request.POST)
    if not form.is_valid():
        return _render_tab(request, domain, "preview", link_form=form)
    _link, plaintext = create_link(
        request.user,  # type: ignore[arg-type]
        domain,
        form.cleaned_data["label"],
        form.ttl_delta(),
    )
    # Das Gastpasswort wird nur in dieser Antwort angezeigt.
    return _render_tab(request, domain, "preview", guest_password=plaintext, no_store=True)


@portal_view
@require_POST
def share_revoke(request: HttpRequest, domain_uuid: uuid.UUID, link_id: int) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    link = get_object_or_404(ShareLink, pk=link_id, domain=domain)
    revoke_link(request.user, domain, link)  # type: ignore[arg-type]
    messages.success(request, f"Gastzugang „{link.label}“ wurde widerrufen.")
    return _done(request, domain, "preview")


@portal_view
@require_POST
def preview_password_renew(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    renew_password(request.user, domain)  # type: ignore[arg-type]
    messages.success(
        request, "Das Vorschaupasswort wurde erneuert. Das bisherige ist ab sofort ungültig."
    )
    return _done(request, domain, "preview")


def _revision_from_post(domain: Domain, key: str) -> Revision | None:
    raw = ""
    try:
        raw = str(uuid.UUID(key))
    except ValueError:
        return None
    return Revision.objects.filter(domain=domain, uuid=raw).first()


@portal_view
@require_POST
def draft_approve(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    draft = _revision_from_post(domain, request.POST.get("draft", ""))
    baseline_raw = request.POST.get("baseline", "")
    baseline = _revision_from_post(domain, baseline_raw) if baseline_raw else None
    if draft is None or (baseline_raw and baseline is None):
        messages.error(request, "Entwurf oder Vergleichsbasis ist unbekannt.")
        return _done(request, domain, "preview")
    try:
        approve_draft(request.user, domain, draft, baseline)  # type: ignore[arg-type]
    except ReleaseError as exc:
        report(request, exc)
    else:
        messages.success(request, f"Revision {draft.number} wurde freigegeben und ist jetzt live.")
    return _done(request, domain, "preview")


@portal_view
@require_POST
def draft_discard(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    draft = _revision_from_post(domain, request.POST.get("draft", ""))
    if draft is None:
        messages.error(request, "Entwurf ist unbekannt.")
        return _done(request, domain, "preview")
    try:
        discard_draft(request.user, domain, draft)  # type: ignore[arg-type]
    except ReleaseError as exc:
        report(request, exc)
    else:
        messages.success(request, f"Revision {draft.number} wurde verworfen.")
    return _done(request, domain, "preview")


_CHANGE_ORDER = {"failed": 0, "collision": 0, "changed": 1, "new": 2, "removed": 3, "unchanged": 4}
_FILTER_TYPES = {"all", "changed", "new", "removed", "failed", "unchanged"}


def _current_job(domain: Domain) -> ReviewJob | None:
    domain = Domain.objects.get(pk=domain.pk)
    if domain.draft_revision_id is None:
        return None
    return (
        ReviewJob.objects.select_related("draft", "baseline", "confirmed_by", "expected_set_by")
        .filter(
            domain=domain, draft_id=domain.draft_revision_id, baseline_id=domain.live_revision_id
        )
        .first()
    )


def _review_context(request: HttpRequest, domain: Domain) -> dict[str, Any]:
    domain = Domain.objects.select_related("draft_revision", "live_revision").get(pk=domain.pk)
    job = _current_job(domain)
    ctx: dict[str, Any] = {"domain": domain, "job": job}
    if job is None:
        return ctx
    kind = request.GET.get("type", "all")
    device = request.GET.get("device", "desktop")
    kind = kind if kind in _FILTER_TYPES else "all"
    device = device if device in {"desktop", "mobile"} else "desktop"
    unexpected = set(review_services.unexpected_urls(job))
    confirmed = set(job.confirmed_unexpected)
    rows: list[dict[str, Any]] = []
    for page in job.pages.prefetch_related("shots"):
        if kind not in {"all", page.change_type}:
            continue
        shots = {s.device: s for s in page.shots.all()}
        shot = shots.get(device)
        if device == "mobile" and kind == "changed" and shot is not None:
            pixel = shot.diff_pixels >= settings.REVIEW_MIN_DIFF_PIXELS
            if not pixel and not (page.struct and not page.struct.get("css_only")):
                continue
        rows.append(
            {
                "page": page,
                "shot": shot,
                "unexpected": page.url in unexpected,
                "confirmed": page.url in confirmed,
            }
        )
    rows.sort(
        key=lambda r: (
            _CHANGE_ORDER.get(r["page"].change_type, 9),
            not r["unexpected"],
            r["page"].url,
        )
    )
    ctx.update(
        {
            "rows": rows,
            "summary": {
                ReviewPage.Change(kind).label: count
                for kind, count in review_services.summary(job).items()
            },
            "unexpected": sorted(unexpected),
            "pending": review_services.pending_unexpected(job),
            "filter_type": kind,
            "filter_device": device,
            "types": [
                ("all", "alle"),
                *(c for c in ReviewPage.Change.choices if c[0] in _FILTER_TYPES),
            ],
            "expected_text": "\n".join(job.expected_paths),
        }
    )
    return ctx


@portal_view
def review(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    return _render_tab(request, domain, "review")


@portal_view
@require_POST
def review_start(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    domain = Domain.objects.get(pk=domain.pk)
    if domain.draft_revision is None:
        messages.error(request, "Es gibt keinen aktiven Entwurf.")
    else:
        review_services.enqueue_review(domain, domain.draft_revision)
        messages.success(request, "Der Review wurde eingereiht.")
    return _done(request, domain, "review")


@portal_view
def review_status(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    job = _current_job(domain)
    response = render(request, "portal/_review_progress.html", {"domain": domain, "job": job})
    if job is None or job.status in {ReviewJob.Status.DONE, ReviewJob.Status.FAILED}:
        response["HX-Refresh"] = "true"
    return response


def _job_for(domain: Domain) -> ReviewJob:
    job = _current_job(domain)
    if job is None:
        raise Http404
    return job


@portal_view
@require_POST
def review_expected(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    job = _job_for(domain)
    review_services.set_expected_paths(request.user, job, request.POST.get("paths", ""))  # type: ignore[arg-type]
    messages.success(request, "Erwartete Pfade wurden gespeichert.")
    return _done(request, domain, "review")


@portal_view
@require_POST
def review_confirm(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    job = _job_for(domain)
    try:
        urls = review_services.confirm_unexpected(request.user, job)  # type: ignore[arg-type]
    except ReleaseError as exc:
        report(request, exc)
    else:
        messages.success(request, f"{len(urls)} unerwartete Änderung(en) bestätigt.")
    return _done(request, domain, "review")


@portal_view
@require_POST
def review_rerun(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    job = _job_for(domain)
    try:
        review_services.rerun(request.user, job)  # type: ignore[arg-type]
    except ReleaseError as exc:
        report(request, exc)
    else:
        messages.success(request, "Der Review wurde neu eingereiht.")
    return _done(request, domain, "review")


@portal_view
def review_page(request: HttpRequest, domain_uuid: uuid.UUID, page_id: int) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    job = _job_for(domain)
    page = get_object_or_404(ReviewPage, pk=page_id, job=job)
    shots = {s.device: s for s in page.shots.all()}
    device = request.GET.get("device", "desktop")
    device = device if device in {"desktop", "mobile"} else "desktop"
    context = {
        "page": page,
        "shot": shots.get(device),
        "shots": shots,
        "device": device,
        "unexpected": page.url in review_services.unexpected_urls(job),
        "min_pixels": settings.REVIEW_MIN_DIFF_PIXELS,
    }
    return _tab(request, domain, "review", "portal/tabs/review_page.html", {**context, "job": job})


@portal_view
def review_image(
    request: HttpRequest, domain_uuid: uuid.UUID, shot_id: int, kind: str
) -> HttpResponseBase:
    domain = _domain_for(request, domain_uuid)
    _require_review(request.user, domain)  # type: ignore[arg-type]
    shot = get_object_or_404(ReviewShot, pk=shot_id, page__job__domain=domain)
    relative = {
        "baseline": shot.baseline_path,
        "draft": shot.draft_path,
        "diff": shot.diff_path,
    }.get(kind)
    if not relative:
        raise Http404
    base = settings.REVIEW_ROOT.resolve()
    path = (base / relative).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise Http404
    response = FileResponse(path.open("rb"), content_type="image/png")
    response["Cache-Control"] = "private, max-age=3600"
    return response


def _functions_context(domain: Domain) -> dict[str, Any]:
    from apps.functions.models import MailJob  # noqa: PLC0415 (nur für diesen Tab nötig)
    from apps.functions.registry import all_types  # noqa: PLC0415

    domain = Domain.objects.select_related("live_revision", "draft_revision").get(pk=domain.pk)
    live_snapshot = domain.live_revision.config_snapshot if domain.live_revision else {}
    return {
        "config_plan": configuration.plan(domain),
        "endpoints": domain.endpoints.order_by("path", "method"),
        "profiles": domain.delivery_profiles.select_related("provider").order_by("name"),
        "providers": domain.smtp_providers.order_by("name"),
        "provider_form": ProviderForm(),
        "secrets": domain.secrets.order_by("environment", "name"),
        "types": all_types(),
        "executions": domain.executions.order_by("-created_at")[:15],
        "mail_jobs": MailJob.objects.filter(domain=domain).order_by("-created_at")[:10],
        "audit": domain.function_audit.select_related("user")[:10],
        "live_paths": sorted(
            f"{e['method']} {e['path']}" for e in live_snapshot.get("endpoints", [])
        ),
        "no_store": True,
    }


@portal_view
def functions(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    if not has_domain_permission(request.user, domain, DomainPermission.FUNCTIONS):
        raise PermissionDenied
    pk = request.GET.get("edit")
    if pk and not pk.isdecimal():
        raise Http404
    endpoint = get_object_or_404(domain.endpoints, pk=pk) if pk else None
    selected = endpoint.function if endpoint else request.GET.get("new")
    wizard = None
    if selected:
        kind = get_type(selected)
        if not kind:
            raise Http404
        wizard = EndpointForm(domain, kind, endpoint)
    return _render_tab(request, domain, "functions", wizard=wizard)


def _stats_context(request: HttpRequest, domain: Domain) -> dict[str, Any]:
    from apps.stats.services import (  # noqa: PLC0415 (nur für diesen Tab nötig)
        MAX_RANGE_DAYS,
        DateRange,
        domain_stats,
        normalize_period,
        today,
    )

    key = normalize_period(request.GET.get("period", ""))
    period: str | DateRange = key
    label = f"Letzte {_PERIOD_LABELS[key]}"
    asked = "start" in request.GET or "end" in request.GET
    form = StatsRangeForm(request.GET if asked else None, today=today(), max_days=MAX_RANGE_DAYS)
    if asked and form.is_valid():
        period = DateRange(**form.cleaned_data)
        key = ""
        label = f"{period.start:%d.%m.%Y} bis {period.end:%d.%m.%Y}"
    return {
        "stats": domain_stats(request.user, domain, period),  # type: ignore[arg-type]
        "period": key,
        "periods": _PERIOD_LABELS,
        "period_label": label,
        "range_form": form,
        "opt_out_path": OPT_OUT_PATH,
        "opt_in_path": OPT_IN_PATH,
        "no_store": True,
    }


@portal_view
def stats(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    if not has_domain_permission(request.user, domain, DomainPermission.STATS):
        raise PermissionDenied
    return _render_tab(request, domain, "stats")


def _dialog_action(request: HttpRequest, draft: EditDraft | None, repo: SourceRepository) -> None:
    run = get_object_or_404(EditRun.objects.select_for_update(), draft=draft)
    action = request.POST.get("action")
    publication = Publication.objects.filter(turn=run.turn).first()
    if publication and (publication.busy or action not in {publication.retry, "reset"}):
        messages.error(request, "Diese Änderungen sind bereits zur Übernahme eingereicht.")
        return
    if action in {"publish", "merge"}:
        from apps.editor.publish import enqueue as enqueue_publication  # noqa: PLC0415 (Vollimage)

        try:
            enqueue_publication(
                run,
                turn=request.POST.get("turn", ""),
                merge=action == "merge",
                confirmed=request.POST.get("unexpected") == "yes",
            )
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            messages.success(request, "Die Änderungen werden jetzt übernommen.")
        return
    if request.POST.get("action") == "retry_review":
        review = get_object_or_404(
            EditReview.objects.select_for_update(),
            suggestion__run=run,
            suggestion__turn=run.turn,
            finished__isnull=False,
        )
        if str(run.turn) == request.POST.get("turn") and review.error:
            review.shots.all().delete()
            review.started = review.finished = None
            review.error = ""
            review.save()
        return
    if request.POST.get("action") == "reset":
        if str(run.turn) != request.POST.get("turn"):
            messages.error(request, "Dieser Dialog ist veraltet.")
            return
        _reset_dialog(request, run, publication)
        return
    try:
        _continue_editor(request, run, repo)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])


def _reset_dialog(request: HttpRequest, run: EditRun, publication: Publication | None) -> None:
    if publication and publication.merged:
        # Der Auftrag ist erledigt. Der Nachweis der Übernahme bleibt bestehen.
        run.draft.delete()
        messages.success(request, "Bereit für die nächste Änderung.")
        return
    if publication and publication.waiting:
        from apps.editor.publish import cancel  # noqa: PLC0415 (Vollimage)

        cancel(publication)
    run.draft.save(update_fields=["updated"])
    run.delete()
    messages.success(request, "Dialog und Vorschläge verworfen. Der Entwurf bleibt erhalten.")


@transaction.atomic
def _continue_editor(request: HttpRequest, run: EditRun, repo: SourceRepository) -> None:
    action = request.POST.get("action", "")
    turn = request.POST.get("turn", "")
    if action in {"retry", "resume", "finalize"}:
        retry_run(repo, run, turn, action)
        messages.success(
            request,
            "Zwischenstand zur Prüfung eingereiht."
            if action == "finalize"
            else "Bearbeitung erneut eingereiht.",
        )
        return
    require_budget(repo, run)
    reply(run, turn, action, request.POST.get("answer", ""))
    if action == "answer" and (request.FILES or "remove_reference" in request.POST):
        probe = RepositoryCheck.objects.filter(
            repository__domain=run.draft.domain, commit=run.draft.commit
        ).first()
        if not probe:
            raise ValidationError("Git-Stand vor dem Upload erneut prüfen.")
        update_media(request, run.draft, probe)


def _save_editor(
    request: HttpRequest, form: DraftForm, repo: SourceRepository, probe: RepositoryCheck
) -> str:
    if not request.user.is_authenticated:
        raise PermissionDenied
    saved = form.save(commit=False)
    saved.allow_images = bool(
        repo.image_profile_id
        and repo.images_per_month
        and repo.images_per_job
        and saved.allow_images
    )
    saved.author = request.user
    saved.domain = repo.domain
    saved.commit = probe.commit
    saved.save()
    update_media(request, saved, probe)
    action = request.POST.get("action")
    if action == "generate":
        enqueue_image(repo, saved, request.POST.get("image_prompt", ""))
        return "Bildanfrage eingereiht."
    if action == "start":
        start_run(repo, saved, probe)
        return "Bearbeitung eingereiht."
    return "Entwurf gespeichert. Die Website bleibt unverändert."


@transaction.atomic
def _draft_context(request: HttpRequest, domain: Domain, *, submit: bool = False) -> dict[str, Any]:
    repositories = SourceRepository.objects.filter(domain=domain, enabled=True)
    if submit:
        repositories = repositories.select_for_update()
    repo = get_object_or_404(repositories)
    probe = RepositoryCheck.objects.filter(repository=repo).first()
    draft = EditDraft.objects.filter(domain=domain, author_id=request.user.pk).first()
    context: dict[str, Any] = {"probe": probe, "draft": draft, "no_store": True}
    context.update(media_context(request, repo, probe, draft))
    run = EditRun.objects.filter(draft=draft).first() if draft else None
    if submit and request.POST.get("action") in {
        "answer",
        "reset",
        "retry",
        "resume",
        "finalize",
        "retry_review",
        "publish",
        "merge",
    }:
        _dialog_action(request, draft, repo)
        return {"saved": True}
    if run:
        if submit:
            messages.error(request, "Bitte zuerst die laufende Bearbeitung beenden.")
        _add_run_context(request, repo, run, context)
        return context
    if not probe or not probe.commit:
        return context
    return _draft_form(request, repo, probe, context, submit=submit)


def media_context(
    request: HttpRequest,
    repo: SourceRepository,
    probe: RepositoryCheck | None,
    draft: EditDraft | None,
) -> dict[str, Any]:
    """Gemeinsame Angaben für Entwurf, Dialog und asynchronen Upload."""
    return {
        "vision": repo.text_profile.supports_vision,
        "reference_limit": MAX_REFERENCES,
        "references": draft.references.defer("payload").order_by("pk") if draft else [],
        "attachments": draft.media.defer("payload").order_by("pk") if draft else [],
        "folders": probe.folders if probe else [],
        "folder": request.POST.get("folder", ""),
        "media_count": settings.EDITOR_MEDIA_COUNT,
        "media_file_size": settings.EDITOR_MEDIA_FILE_BYTES,
        "media_total": settings.EDITOR_MEDIA_TOTAL_BYTES,
    }


def _add_run_context(
    request: HttpRequest, repo: SourceRepository, run: EditRun, context: dict[str, Any]
) -> None:
    domain = repo.domain
    review = EditReview.objects.filter(suggestion__turn=run.turn, suggestion__run=run).first()
    publication = Publication.objects.filter(turn=run.turn).first()
    profile = repo.text_profile
    next_calls = allowance(profile, run.calls)
    can_publish = has_domain_permission(request.user, domain, DomainPermission.PUBLISH_SOURCE)
    issues = bool(review and review.shots.exclude(issues=[]).exists())
    probe = context["probe"]
    context.update(
        publishable=bool(review and review.finished and not review.error)
        and not issues
        and not publication
        and can_publish
        and not (probe and probe.can_write is False),
        publication=publication,
        revision=Revision.objects.filter(domain=domain, git_commit=publication.merged).first()
        if publication and publication.merged
        else None,
        can_publish=can_publish,
        unexpected=review and review.shots.filter(unexpected=True).exists(),
        issues=issues,
        review=review,
        partial=bool(run.dialog) and run.dialog[-1]["content"] == PARTIAL,
        shots=review.shots.defer("before", "after", "difference")
        if review and review.finished and not review.error
        else [],
        run=run,
        traces=steps(list(available(run).defer("encrypted"))),
        checkpoint_files=EditCheckpoint.objects.filter(run=run)
        .values_list("files", flat=True)
        .first()
        if run.state == EditRun.State.PAUSED
        else None,
        call_limit=profile.max_calls,
        session_limit=profile.max_session_calls,
        next_calls=next_calls,
        warn_limit=run.turn_calls * 5 >= profile.max_calls * 4
        or (profile.max_session_calls and run.calls * 5 >= profile.max_session_calls * 4),
        suggestions=run.suggestions.defer("changes").order_by("-pk"),
        has_diff=run.suggestions.exclude(diff="").exists(),
    )


def _discard_editor_draft(request: HttpRequest, draft: EditDraft | None) -> None:
    if draft and request.POST.get("version") == draft.updated.isoformat():
        draft.delete()
        messages.success(request, "Auftragsentwurf verworfen.")
    else:
        messages.error(request, "Der Entwurf wurde inzwischen geändert.")


def _draft_form(
    request: HttpRequest,
    repo: SourceRepository,
    probe: RepositoryCheck,
    context: dict[str, Any],
    *,
    submit: bool,
) -> dict[str, Any]:
    draft: EditDraft | None = context["draft"]
    if submit and request.POST.get("action") == "discard":
        _discard_editor_draft(request, draft)
        return {"saved": True}
    form = DraftForm(request.POST if submit else None, probe=probe, instance=draft)
    if submit and form.is_valid():
        try:
            with transaction.atomic():
                success = _save_editor(request, form, repo, probe)
        except ValidationError as exc:
            form.add_error(None, exc)
            if draft:
                draft.refresh_from_db()
        else:
            messages.success(request, success)
            return {"saved": True}
    context.update(
        form=form,
        pages=sorted(probe.pages),
        version=form.current,
        async_upload=True,
        image_enabled=repo.image_profile_id and repo.images_per_month and repo.images_per_job,
        image_prompt=request.POST.get("image_prompt", "") if submit else "",
        image_remaining=remaining(repo, draft),
    )
    return context


@portal_view
@require_http_methods(["GET", "POST"])
def editor(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    if not has_domain_permission(request.user, domain, DomainPermission.EDIT_SOURCE):
        raise PermissionDenied
    context = _draft_context(request, domain, submit=request.method == "POST")
    if context.get("saved"):
        if not is_htmx(request):
            return redirect("portal:editor", domain_uuid=domain.uuid)
        context = _draft_context(request, domain)
    return _tab(request, domain, "editor", "portal/tabs/editor.html", context)


@portal_view
@require_http_methods(["GET", "HEAD"])
def editor_trace(
    request: HttpRequest, domain_uuid: uuid.UUID, run_id: int, entry_id: int | None = None
) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    if not has_domain_permission(request.user, domain, DomainPermission.EDIT_SOURCE):
        raise PermissionDenied
    runs = EditRun.objects.filter(
        draft__domain=domain, draft__domain__sourcerepository__enabled=True
    )
    debug = request.user.is_superuser
    if not debug:
        runs = runs.filter(draft__author_id=request.user.pk)
    run = get_object_or_404(runs, pk=run_id)
    entries = available(run)
    if entry_id is not None:
        entry = get_object_or_404(entries, pk=entry_id)
        data = json.dumps(export(entry, debug=debug), indent=2, ensure_ascii=False)
        if is_htmx(request):
            response = render(request, "portal/_editor_detail.html", {"data": data})
        else:
            response = HttpResponse(data, content_type="application/json")
    else:
        response = HttpResponse(content_type="application/json")
        response["Content-Disposition"] = f'attachment; filename="editor-{run.pk}.json"'
        response.write("[")
        for index, item in enumerate(entries.iterator(chunk_size=4)):
            if index:
                response.write(",")
            response.write(json.dumps(export(item, debug=debug), ensure_ascii=False))
        response.write("]")
    response["Cache-Control"] = _PRIVATE_CACHE_CONTROL
    return response


@portal_view
@require_http_methods(["GET", "HEAD"])
def editor_media(request: HttpRequest, domain_uuid: uuid.UUID, media_id: int) -> FileResponse:
    domain = _domain_for(request, domain_uuid)
    if not has_domain_permission(request.user, domain, DomainPermission.EDIT_SOURCE):
        raise PermissionDenied
    item = get_object_or_404(
        EditMedia,
        pk=media_id,
        draft__domain=domain,
        draft__author_id=request.user.pk,
        draft__domain__sourcerepository__enabled=True,
        finished__isnull=False,
        error="",
    )
    response = FileResponse(
        BytesIO(bytes(item.payload)),
        content_type=item.mime,
        as_attachment=item.mime == "application/pdf",
        filename=item.path.rsplit("/", 1)[1],
    )
    response["Cache-Control"] = _PRIVATE_CACHE_CONTROL
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@portal_view
@require_http_methods(["GET", "HEAD"])
def editor_shot(
    request: HttpRequest, domain_uuid: uuid.UUID, shot_id: int, kind: str
) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    if not has_domain_permission(request.user, domain, DomainPermission.EDIT_SOURCE):
        raise PermissionDenied
    if kind not in {"before", "after", "difference"}:
        raise Http404
    shot = get_object_or_404(
        EditShot.objects.only(kind),
        pk=shot_id,
        review__finished__isnull=False,
        review__error="",
        review__suggestion__run__draft__domain=domain,
        review__suggestion__run__draft__author_id=request.user.pk,
        review__suggestion__run__draft__domain__sourcerepository__enabled=True,
    )
    image = getattr(shot, kind)
    if not image:
        raise Http404
    response = HttpResponse(bytes(image), content_type="image/png")
    response["Cache-Control"] = _PRIVATE_CACHE_CONTROL
    return response
