"""Review-Worker: arbeitet Jobs außerhalb des HTTP-Requests ab."""

import hashlib
import logging
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.releases import storage
from apps.releases.inventory import html_files
from apps.releases.models import Revision

from . import cache
from .browser_slot import with_browser_slot
from .compare import PageStructure, compare_images, diff_structure, read_structure
from .isolated import remote_renderer
from .models import Device, ReviewJob, ReviewPage, ReviewShot
from .render import PlaywrightRenderer, Renderer, RenderResult

logger = logging.getLogger(__name__)
MAX_CRASHES = 3
RendererFactory = Callable[[dict[str, Path]], AbstractContextManager[Renderer]]


class _ThreadedRenderer:
    """Führt alle Browser-Aufrufe in einem eigenen Thread aus.

    Playwrights synchrone API belegt die Ereignisschleife ihres Threads. Datenbankzugriffe
    des Workers laufen deshalb im Hauptthread und nicht im Browser-Thread.
    """

    def __init__(self, inner: PlaywrightRenderer, executor: ThreadPoolExecutor) -> None:
        self._inner = inner
        self._executor = executor

    def render(self, revision_key: str, url: str, device: str) -> RenderResult:
        return self._executor.submit(self._inner.render, revision_key, url, device).result()

    def close(self) -> None:
        self._executor.submit(self._inner.close).result()


@contextmanager
def playwright_renderer(roots: dict[str, Path]) -> Iterator[Renderer]:
    if settings.RENDER_SOCKET:
        with remote_renderer(roots) as remote:
            yield remote
        return
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="review-browser")
    inner = PlaywrightRenderer(roots)
    try:
        executor.submit(inner.__enter__).result()
        renderer = _ThreadedRenderer(inner, executor)
        try:
            yield renderer
        finally:
            renderer.close()
    finally:
        executor.shutdown(wait=True)


def _lock_attempt(job: ReviewJob) -> None:
    ReviewJob.objects.select_for_update().get(
        pk=job.pk, status=ReviewJob.Status.RUNNING, attempts=job.attempts
    )


def requeue_stale_jobs() -> int:
    """Jobs, deren Worker abgestürzt ist, werden erneut eingereiht.

    Kommt ein Job mehrmals hintereinander nicht voran, gilt er als fehlgeschlagen. Sonst
    würde er als ältester Job alle anderen dauerhaft aufhalten.
    """
    limit = timezone.now() - timedelta(seconds=settings.REVIEW_STALE_AFTER_SECONDS)
    stale = ReviewJob.objects.filter(status=ReviewJob.Status.RUNNING, heartbeat_at__lt=limit)
    given_up = stale.filter(crashes__gte=MAX_CRASHES - 1)
    for job_id in list(given_up.values_list("pk", flat=True)):
        message = f"Der Worker wurde {MAX_CRASHES}-mal ohne Fortschritt abgebrochen."
        if given_up.filter(pk=job_id).update(
            status=ReviewJob.Status.FAILED,
            error=f"{message} Mögliche Ursache: zu wenig Arbeitsspeicher oder zu große Seiten.",
            finished_at=timezone.now(),
        ):
            logger.error("Review-Job %s: %s", job_id, message)
    return stale.update(status=ReviewJob.Status.QUEUED, crashes=F("crashes") + 1)


def claim_next() -> ReviewJob | None:
    """Übernimmt den ältesten wartenden Job. Mehrere Worker blockieren sich nicht."""
    with transaction.atomic():
        job = (
            ReviewJob.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("domain", "draft", "baseline")
            .filter(status=ReviewJob.Status.QUEUED)
            .order_by("created_at")
            .first()
        )
        if job is None:
            return None
        job.status = ReviewJob.Status.RUNNING
        job.attempts += 1
        job.started_at = timezone.now()
        job.heartbeat_at = job.started_at
        job.error = ""
        job.save(update_fields=["status", "attempts", "started_at", "heartbeat_at", "error"])
        return job


@with_browser_slot
def run_next_job(factory: RendererFactory = playwright_renderer) -> bool:
    """Arbeitet einen Job ab. Liefert `False`, wenn nichts zu tun war."""
    requeue_stale_jobs()
    job = claim_next()
    if job is None:
        return False
    try:
        _execute(job, factory)
    except Exception as exc:
        logger.exception("Review-Job %s fehlgeschlagen", job.pk)
        job.status = ReviewJob.Status.FAILED
        job.error = f"{type(exc).__name__}: {exc}"[:1000]
    else:
        job.status = ReviewJob.Status.DONE
    job.finished_at = timezone.now()
    ReviewJob.objects.filter(
        pk=job.pk, status=ReviewJob.Status.RUNNING, attempts=job.attempts
    ).update(status=job.status, error=job.error, finished_at=job.finished_at)
    return True


def _inventory(root: Path | None) -> dict[str, Path]:
    return dict(html_files(root)) if root is not None else {}


def _root_for(job: ReviewJob, revision: Revision | None) -> Path | None:
    if revision is None:
        return None
    if revision.domain_id != job.domain_id:
        raise ValueError("Revision gehört nicht zur Review-Domain.")
    root = storage.artifact_path(job.domain.uuid, revision.artifact_hash)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Release fehlt oder ist ungültig.")
    return root


def _save_png(job: ReviewJob, key: str, name: str, data: bytes) -> str:
    relative = f"{job.pk}/{job.attempts}/{key}/{name}.png"
    target = Path(settings.REVIEW_ROOT) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return relative


def _execute(job: ReviewJob, factory: RendererFactory) -> None:
    draft_root = _root_for(job, job.draft)
    base_root = _root_for(job, job.baseline)
    draft_inv, base_inv = _inventory(draft_root), _inventory(base_root)
    urls = sorted(set(draft_inv) | set(base_inv))
    if len(urls) > settings.REVIEW_MAX_PAGES:
        raise RuntimeError(
            f"Zu viele Seiten für den Review ({len(urls)}, erlaubt {settings.REVIEW_MAX_PAGES})."
        )
    lowered: dict[str, list[str]] = {}
    for url in urls:
        lowered.setdefault(url.lower(), []).append(url)
    collisions = {u for group in lowered.values() if len(group) > 1 for u in group}

    pages = _prepare(job, urls, collisions)
    pending = [page for page in pages if not page.processed]
    if not pending:
        return
    roots: dict[str, Path] = {}
    if draft_root:
        roots[job.draft.uuid.hex] = draft_root
    if base_root and job.baseline:
        roots[job.baseline.uuid.hex] = base_root
    with factory(roots) as inner:
        renderer = cache.CachedRenderer(job, inner)
        for page in pending:
            _process_page(job, page, renderer, draft_inv.get(page.url), base_inv.get(page.url))


def _prepare(job: ReviewJob, urls: list[str], collisions: set[str]) -> list[ReviewPage]:
    profile = cache.profile()
    existing = {p.url: p for p in job.pages.prefetch_related("shots")}
    keep = {
        url for url, p in existing.items() if job.render_profile == profile and cache.reusable(p)
    }
    with transaction.atomic():
        _lock_attempt(job)
        if existing:
            job.pages.exclude(url__in=keep.intersection(urls)).delete()
        new = [
            ReviewPage(
                job=job,
                url=url,
                processed=url in collisions,
                change_type=ReviewPage.Change.COLLISION
                if url in collisions
                else ReviewPage.Change.UNCHANGED,
                error="URL kollidiert mit einer anderen Datei (Groß-/Kleinschreibung)."
                if url in collisions
                else "",
            )
            for url in urls
            if url not in keep
        ]
        existing.update({p.url: p for p in ReviewPage.objects.bulk_create(new)})
        pages = [existing[url] for url in urls]
        job.render_profile = profile
        job.total_pages = len(pages)
        job.done_pages = sum(p.processed for p in pages)
        job.heartbeat_at = timezone.now()
        job.save(update_fields=["render_profile", "total_pages", "done_pages", "heartbeat_at"])
        return pages


def _read(path: Path | None) -> PageStructure | None:
    return read_structure(path) if path else None


def _file_hash(path: Path | None) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path else ""


def _structure_change(
    page: ReviewPage, draft_file: Path | None, base_file: Path | None
) -> dict[str, Any]:
    """Strukturunterschied einer Seite. Setzt außerdem das Weiterleitungsziel."""
    new_struct, old_struct = _read(draft_file), _read(base_file)
    struct = diff_structure(old_struct, new_struct)
    present = new_struct or old_struct
    page.redirect_to = (present or PageStructure()).redirect_to
    if present is not None and (draft_file is None or base_file is None):
        return {
            "title": {
                "old": old_struct.title if old_struct else "",
                "new": new_struct.title if new_struct else "",
            }
        }
    return struct


def _process_page(
    job: ReviewJob,
    page: ReviewPage,
    renderer: Renderer,
    draft_file: Path | None,
    base_file: Path | None,
) -> None:
    struct = _structure_change(page, draft_file, base_file)
    key = hashlib.sha256(page.url.encode()).hexdigest()
    failed = False
    pixel_changed = False
    ctx = _PageContext(job, page, renderer, key, draft_file is not None, base_file is not None)
    shots = [_shoot(ctx, device) for device in Device.values]
    for shot in shots:
        failed = failed or shot.status == ReviewShot.ShotStatus.FAILED
        pixel_changed = pixel_changed or shot.diff_pixels >= settings.REVIEW_MIN_DIFF_PIXELS
    page.struct = _classify(ctx, struct, failed=failed, pixel_changed=pixel_changed)
    page.processed = True
    with transaction.atomic():
        _lock_attempt(job)
        ReviewShot.objects.bulk_create(shots)
        page.save()
        job.done_pages += 1
        job.heartbeat_at = timezone.now()
        job.crashes = 0
        job.save(update_fields=["heartbeat_at", "done_pages", "crashes"])


@dataclass(frozen=True)
class _PageContext:
    job: ReviewJob
    page: ReviewPage
    renderer: Renderer
    key: str
    has_draft: bool
    has_base: bool


def _classify(
    ctx: _PageContext, struct: dict[str, Any], *, failed: bool, pixel_changed: bool
) -> dict[str, Any]:
    """Legt die Änderungsart fest. Gibt die (ggf. ergänzte) Strukturänderung zurück."""
    page = ctx.page
    if failed:
        page.change_type = ReviewPage.Change.FAILED
        page.error = "Mindestens ein Screenshot ist fehlgeschlagen."
    elif not ctx.has_draft:
        page.change_type = ReviewPage.Change.REMOVED
    elif not ctx.has_base:
        page.change_type = ReviewPage.Change.NEW
    elif struct or pixel_changed:
        page.change_type = ReviewPage.Change.CHANGED
        return struct or {"css_only": True}
    else:
        page.change_type = ReviewPage.Change.UNCHANGED
    return struct


def _shoot(ctx: _PageContext, device: str) -> ReviewShot:
    job, page = ctx.job, ctx.page
    shot = ReviewShot(page=page, device=device, status=ReviewShot.ShotStatus.OK)
    if page.redirect_to:
        shot.status = ReviewShot.ShotStatus.SKIPPED
        shot.error = f"Weiterleitung nach {page.redirect_to}"
        return shot
    base_png = draft_png = None
    errors: list[str] = []
    if ctx.has_base and job.baseline:
        result = ctx.renderer.render(job.baseline.uuid.hex, page.url, device)
        base_png = result.png
        if result.png is None:
            errors.append(f"Vergleichsbasis: {result.error}")
        else:
            shot.baseline_path = _save_png(job, ctx.key, f"{device}-baseline", result.png)
            shot.checksums["baseline"] = hashlib.sha256(result.png).hexdigest()
    if ctx.has_draft:
        result = ctx.renderer.render(job.draft.uuid.hex, page.url, device)
        draft_png = result.png
        if result.png is None:
            errors.append(f"Draft: {result.error}")
        else:
            shot.draft_path = _save_png(job, ctx.key, f"{device}-draft", result.png)
            shot.checksums["draft"] = hashlib.sha256(result.png).hexdigest()
    if errors:
        shot.status = ReviewShot.ShotStatus.FAILED
        shot.error = "; ".join(errors)
        logger.error("Review-Job %s, %s (%s): %s", job.pk, page.url, device, shot.error)
    elif base_png and draft_png:
        diff = compare_images(base_png, draft_png, settings.REVIEW_PIXEL_TOLERANCE)
        shot.diff_pixels, shot.diff_ratio = diff.pixels, diff.ratio
        shot.diff_path = _save_png(job, ctx.key, f"{device}-diff", diff.image)
        shot.checksums["diff"] = hashlib.sha256(diff.image).hexdigest()
    return shot
