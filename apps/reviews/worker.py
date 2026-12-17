"""Review-Worker: arbeitet Jobs außerhalb des HTTP-Requests ab."""

import hashlib
import logging
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.releases import storage
from apps.releases.inventory import html_files
from apps.releases.models import Revision

from .compare import PageStructure, compare_images, diff_structure, read_structure
from .models import Device, ReviewJob, ReviewPage, ReviewShot
from .render import PlaywrightRenderer, Renderer, RenderResult

logger = logging.getLogger(__name__)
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


def _heartbeat(job: ReviewJob) -> None:
    job.heartbeat_at = timezone.now()
    job.save(update_fields=["heartbeat_at", "done_pages"])


def requeue_stale_jobs() -> int:
    """Jobs, deren Worker abgestürzt ist, werden erneut eingereiht."""
    limit = timezone.now() - timedelta(seconds=settings.REVIEW_STALE_AFTER_SECONDS)
    return ReviewJob.objects.filter(status=ReviewJob.Status.RUNNING, heartbeat_at__lt=limit).update(
        status=ReviewJob.Status.QUEUED
    )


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
    job.save(update_fields=["status", "error", "finished_at"])
    return True


def _inventory(root: Path | None) -> dict[str, Path]:
    return dict(html_files(root)) if root is not None else {}


def _root_for(domain_uuid: uuid.UUID, revision: Revision | None) -> Path | None:
    if revision is None:
        return None
    storage.link_revision(domain_uuid, revision.uuid, revision.artifact_hash)
    return storage.revision_path(domain_uuid, revision.uuid)


def _save_png(job: ReviewJob, key: str, name: str, data: bytes) -> str:
    relative = f"{job.pk}/{key}/{name}.png"
    target = Path(settings.REVIEW_ROOT) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return relative


def _execute(job: ReviewJob, factory: RendererFactory) -> None:
    domain = job.domain
    draft_root = _root_for(domain.uuid, job.draft)
    base_root = _root_for(domain.uuid, job.baseline)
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

    pages: dict[str, ReviewPage] = {}
    for url in urls:
        pages[url] = ReviewPage.objects.create(
            job=job,
            url=url,
            change_type=ReviewPage.Change.COLLISION
            if url in collisions
            else ReviewPage.Change.UNCHANGED,
            error="URL kollidiert mit einer anderen Datei (Groß-/Kleinschreibung)."
            if url in collisions
            else "",
            processed=url in collisions,
        )
    job.total_pages = len(urls)
    job.done_pages = 0
    job.save(update_fields=["total_pages", "done_pages"])

    roots: dict[str, Path] = {}
    if draft_root:
        roots[job.draft.uuid.hex] = draft_root
    if base_root and job.baseline:
        roots[job.baseline.uuid.hex] = base_root
    with factory(roots) as renderer:
        for url in urls:
            if url in collisions:
                job.done_pages += 1
                _heartbeat(job)
                continue
            _process_page(job, pages[url], renderer, draft_inv.get(url), base_inv.get(url))
            job.done_pages += 1
            _heartbeat(job)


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
    key = hashlib.sha1(page.url.encode(), usedforsecurity=False).hexdigest()[:12]
    failed = False
    pixel_changed = False
    ctx = _PageContext(job, page, renderer, key, draft_file is not None, base_file is not None)
    for device in Device.values:
        shot = _shoot(ctx, device)
        failed = failed or shot.status == ReviewShot.ShotStatus.FAILED
        pixel_changed = pixel_changed or shot.diff_pixels >= settings.REVIEW_MIN_DIFF_PIXELS
    page.struct = _classify(ctx, struct, failed=failed, pixel_changed=pixel_changed)
    page.processed = True
    page.save()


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
        shot.save()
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
    if ctx.has_draft:
        result = ctx.renderer.render(job.draft.uuid.hex, page.url, device)
        draft_png = result.png
        if result.png is None:
            errors.append(f"Draft: {result.error}")
        else:
            shot.draft_path = _save_png(job, ctx.key, f"{device}-draft", result.png)
    if errors:
        shot.status = ReviewShot.ShotStatus.FAILED
        shot.error = "; ".join(errors)
    elif base_png and draft_png:
        diff = compare_images(base_png, draft_png, settings.REVIEW_PIXEL_TOLERANCE)
        shot.diff_pixels, shot.diff_ratio = diff.pixels, diff.ratio
        shot.diff_path = _save_png(job, ctx.key, f"{device}-diff", diff.image)
    shot.save()
    return shot
