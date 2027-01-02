"""Vergleiche private Vorschläge mit ihrem Git-Stand im gemeinsamen Browser."""

import hashlib
import json
import logging
import uuid
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urljoin, urlsplit

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from PIL import Image

from apps.releases import metadata, templates
from apps.releases.archive import safe_relative_path
from apps.releases.errors import InvalidArchiveError
from apps.releases.inventory import url_for_html_file
from apps.reviews.browser_slot import with_browser_slot
from apps.reviews.compare import (
    PageStructure,
    compare_images,
    diff_structure,
    parse_structure,
)
from apps.reviews.isolated import editor_renderer
from apps.reviews.models import ReviewJob
from apps.reviews.render import DEVICES, Renderer, RenderResult, new_revision_key
from config.errorlog import log_failure

from . import agent, hugo
from .checks import refresh
from .git import OUTDATED, GitError, GitReader, OutdatedError
from .harness import HarnessError
from .models import EditDraft, EditReview, EditRun, EditShot
from .projects import media_file
from .runs import allowance
from .workspace import source_path

logger = logging.getLogger(__name__)

MAX_SHOTS_BYTES = 100 * 1024 * 1024
Site = dict[str, bytes]


@transaction.atomic
def claim() -> EditReview | None:
    if stale := EditReview.objects.filter(
        finished=None, started__lt=timezone.now() - timedelta(minutes=60)
    ).update(finished=timezone.now(), error="Browserprüfung unterbrochen."):
        logger.error("%s Browserprüfung(en) nach 60 Minuten abgebrochen", stale)
    if ReviewJob.objects.filter(
        status__in=[ReviewJob.Status.QUEUED, ReviewJob.Status.RUNNING]
    ).exists():
        return None
    review = (
        EditReview.objects.select_for_update(skip_locked=True, of=("self",))
        .filter(
            started=None,
            finished=None,
            suggestion__run__state=EditRun.State.READY,
            suggestion__turn=F("suggestion__run__turn"),
        )
        .select_related("suggestion__run__draft__domain", "suggestion__run__draft__author")
        .order_by("pk")
        .first()
    )
    if review:
        review.started = timezone.now()
        review.save(update_fields=["started"])
    return review


def digest(files: Site) -> str:
    values = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def changes(review: EditReview) -> Site:
    kind = review.suggestion.run.profile.get("project_type", "")
    files = {
        str(source_path(p, kind)): text.encode() for p, text in review.suggestion.changes.items()
    }
    for item in review.suggestion.run.draft.media.all():
        path = item.path.removeprefix("/")
        if not item.ready or not media_file(path) or str(safe_relative_path(path)) != path:
            raise HarnessError("Medienprüfung oder Dateiname fehlerhaft.")
        files[path] = bytes(item.payload)
    return files


def _render(files: Site) -> Site:
    with TemporaryDirectory() as directory:
        staging = Path(directory)
        for name, data in files.items():
            path = staging / "content" / safe_relative_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
        try:
            result = templates.render_output(staging)
        except InvalidArchiveError as exc:
            raise HarnessError(str(exc)) from exc
        if not set(json.loads(files[metadata.manifest(files)])["pages"]).issubset(result.files):
            raise HarnessError("Template-Ausgabe unvollständig.")
        return {name: (staging / "rendered" / name).read_bytes() for name in result.files}


class ProposalBuildError(HarnessError):
    """Nur Fehler im Vorschlag kommen für eine Korrektur infrage."""


def hugo_sites(run: EditRun, base: Site, patch: Site) -> tuple[Site, Site]:
    before, old = hugo.build(base)
    try:
        after, new = hugo.build(base | patch)
    except hugo.InvalidBuildError as exc:
        raise ProposalBuildError("Hugo kann den geänderten Stand nicht bauen.") from exc
    if hugo.html_urls(before) - hugo.html_urls(after):
        raise ProposalBuildError("Hugo-Ausgabe enthält nicht alle bisherigen HTML-Pfade.")
    if old.items() - new.items() or (run.target and new.get(run.draft.path) != run.target):
        raise ProposalBuildError("Hugo-Ausgabe enthält nicht alle erwarteten Seiten und Pfade.")
    return before, after


def sites(review: EditReview) -> tuple[Site, Site]:
    run = review.suggestion.run
    repo = agent.authorize(run, EditRun.State.READY)
    inventory, workspace, assets = GitReader(repo).checkout(writable=frozenset())
    if inventory.commit != run.draft.commit:
        raise OutdatedError(OUTDATED)
    base = assets | {p: workspace.read_file(p).content.encode() for p in workspace.list_files()}
    files = changes(review)
    patch = inventory.git_files(files)
    review.digest = digest(files)
    if inventory.kind == "hugo":
        return hugo_sites(run, base, patch)
    if metadata.manifest(base) in metadata.TEMPLATES:
        before = _render(base)
        after = _render(base | patch)
        if before.keys() - after.keys():
            raise HarnessError("Seiten entfernen ist im Template-Editor nicht möglich.")
        return before, after
    return base, base | patch


def missing(url: str, page: PageStructure | None, files: Site) -> set[str]:
    if page is None:
        return set()
    errors = set()
    base_url = urljoin(url, page.base_href or "")
    for link in page.links:
        parts = urlsplit(urljoin(base_url, link))
        path = unquote(parts.path).lstrip("/")
        if (
            not parts.scheme
            and not parts.netloc
            and path not in files
            and path.rstrip("/") + ("/" if path else "") + "index.html" not in files
        ):
            errors.add(f"Link fehlt: /{path[:160]}")
    return errors


def capture(renderer: Renderer, key: str, url: str, device: str) -> RenderResult:
    shot = renderer.render(key, quote(url), device)
    if not shot.png or shot.error:
        logger.error("Browseraufnahme %s (%s): %s", url[:160], device, shot.error)
        raise HarnessError(f"Browseraufnahme fehlgeschlagen für {url[:160]} ({device}).")
    return shot


def pixel_diff(before: RenderResult, after: RenderResult) -> tuple[int, bytes | None]:
    if not before.png or not after.png:
        return 0, None
    delta = compare_images(before.png, after.png, settings.REVIEW_PIXEL_TOLERANCE)
    return delta.pixels, delta.image


def compare_page(
    review: EditReview, renderer: Renderer, versions: dict[str, Site], path: str
) -> list[EditShot]:
    a, b = versions
    base, proposal = versions.values()
    url = url_for_html_file(path)
    old = parse_structure(base[path].decode()) if path in base else None
    new = parse_structure(proposal[path].decode())
    structure = diff_structure(old, new)
    broken = missing(url, new, proposal) - missing(url, old, base)
    draft = review.suggestion.run.draft
    outside = draft.scope != EditDraft.Scope.SITE and url != draft.path
    results = []
    for device in DEVICES:
        before = capture(renderer, a, url, device) if old else RenderResult()
        after = capture(renderer, b, url, device)
        issues = sorted(broken | (set(after.issues) - set(before.issues)))
        pixels, difference = pixel_diff(before, after)
        changed = bool(not old or structure or issues or pixels >= settings.REVIEW_MIN_DIFF_PIXELS)
        if changed or url == draft.path or path in review.suggestion.changes:
            results.append(
                EditShot(
                    review=review,
                    url=url,
                    device=device,
                    unexpected=bool(outside and changed),
                    issues=issues,
                    structure=structure,
                    pixels=pixels,
                    before=before.png,
                    after=after.png or b"",
                    difference=difference,
                )
            )
    return results


def check(review: EditReview) -> int:
    base, proposal = sites(review)
    versions = {new_revision_key(): base, new_revision_key(): proposal}
    pages = sorted(p for p in proposal if p.lower().endswith((".html", ".htm")))
    if not pages or len(pages) > settings.REVIEW_MAX_PAGES:
        raise HarnessError("Seitenlimit für die Browserprüfung prüfen.")
    budget = MAX_SHOTS_BYTES
    run = review.suggestion.run
    with editor_renderer(versions) as renderer:
        for path in pages:
            agent.authorize(run, EditRun.State.READY)
            shots = compare_page(review, renderer, versions, path)
            budget -= sum(
                len(data or b"") for s in shots for data in (s.before, s.after, s.difference)
            )
            if budget < 0:
                raise HarnessError("Aufnahmen überschreiten 100 MiB.")
            with transaction.atomic():
                if (
                    not EditReview.objects.select_for_update()
                    .filter(pk=review.pk, finished=None)
                    .exists()
                ):
                    raise HarnessError("Browserprüfung beendet.")
                EditShot.objects.bulk_create(shots)
    return len(pages)


@transaction.atomic
def correct_build(review: EditReview, error: str) -> None:
    run = review.suggestion.run
    if not EditReview.objects.filter(pk=review.pk, finished=None).update(
        finished=timezone.now(), error=error, proposal_failed=True
    ):
        return
    if (
        not run.turn_calls
        or run.turn_calls
        >= allowance(run.draft.domain.sourcerepository.text_profile, run.calls - run.turn_calls)
        or run.suggestions.filter(review__proposal_failed=True)
        .exclude(pk=review.suggestion_id)
        .exists()
    ):
        return
    EditRun.objects.filter(
        pk=run.pk,
        turn=review.suggestion.turn,
        state=EditRun.State.READY,
        draft__updated=run.version,
    ).update(turn=uuid.uuid4(), state=EditRun.State.QUEUED)


@with_browser_slot
def run_next_review() -> bool:
    review = claim()
    if not review:
        return False
    current = EditReview.objects.filter(pk=review.pk, finished=None)
    failure: Exception
    try:
        pages = check(review)
    except ProposalBuildError as exc:
        log_failure(logger, exc, "Browserprüfung %s", review.pk)
        correct_build(review, str(exc))
        return True
    except (GitError, HarnessError) as exc:
        failure, error = exc, str(exc)
    except (
        InvalidArchiveError,
        ValueError,
        TypeError,
        OSError,
        Image.DecompressionBombError,
        RecursionError,
    ) as exc:
        failure, error = exc, "Browser nicht erreichbar oder Vergleich fehlgeschlagen."
    else:
        current.update(finished=timezone.now(), pages=pages, digest=review.digest)
        return True
    log_failure(logger, failure, "Browserprüfung %s", review.pk)
    current.update(finished=timezone.now(), error=error)
    if isinstance(failure, OutdatedError):
        refresh(review.suggestion.run.draft.domain_id, review.suggestion.run.draft.commit)
    return True
