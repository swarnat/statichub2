"""Vergleichsbilder stammen immer aus derselben Domain und unveränderlichen Revision."""

import hashlib
import json
import logging
from importlib.metadata import version
from pathlib import Path

from django.conf import settings
from django.db.models import Q

from config.errorlog import log_failure

from .models import Device, ReviewJob, ReviewPage, ReviewShot
from .render import Renderer, RenderResult

logger = logging.getLogger(__name__)


def profile() -> str:
    options = (
        version("playwright"),
        version("pillow"),
        settings.REVIEW_MAX_SHOT_HEIGHT,
        settings.REVIEW_PAGE_TIMEOUT_MS,
        settings.REVIEW_ALLOWED_EXTERNAL_HOSTS,
        settings.REVIEW_MIN_DIFF_PIXELS,
        settings.REVIEW_PIXEL_TOLERANCE,
        settings.RENDER_SOCKET,
        settings.REVIEW_CACHE_VERSION,
    )
    digest = hashlib.sha256(json.dumps(options).encode())
    image_profile = Path("/opt/render-profile")
    if image_profile.is_file():
        digest.update(image_profile.read_bytes())
    for module in ("render.py", "isolated.py", "compare.py", "worker.py"):
        digest.update(Path(__file__).with_name(module).read_bytes())
    return digest.hexdigest()


def read_image(shot: ReviewShot, side: str) -> bytes | None:
    relative = getattr(shot, f"{side}_path")
    if not relative or not shot.checksums.get(side):
        return None
    folder = Path(settings.REVIEW_ROOT) / str(shot.page.job_id)
    try:
        path = (Path(settings.REVIEW_ROOT) / relative).resolve(strict=True)
        if not path.is_relative_to(folder.resolve()):
            return None
        image = path.read_bytes()
    except (OSError, RuntimeError) as exc:
        log_failure(logger, exc, "Review-Cache nicht nutzbar", level=logging.WARNING)
        return None
    return image if hashlib.sha256(image).hexdigest() == shot.checksums[side] else None


def reusable(page: ReviewPage) -> bool:
    if not page.processed or page.change_type == ReviewPage.Change.FAILED:
        return False
    if page.change_type == ReviewPage.Change.COLLISION:
        return True
    shots = {shot.device: shot for shot in page.shots.all()}
    if set(shots) != set(Device.values):
        return False
    if page.redirect_to:
        return all(s.status == ReviewShot.ShotStatus.SKIPPED for s in shots.values())
    sides = ["baseline", "draft", "diff"]
    if page.change_type == ReviewPage.Change.NEW:
        sides = ["draft"]
    elif page.change_type == ReviewPage.Change.REMOVED:
        sides = ["baseline"]
    return all(
        s.status == ReviewShot.ShotStatus.OK and all(read_image(s, k) for k in sides)
        for s in shots.values()
    )


class CachedRenderer:
    """Nur die Live-Basis wiederverwenden. Drafts werden stets frisch gerendert."""

    def __init__(self, job: ReviewJob, inner: Renderer) -> None:
        self.inner = inner
        self.key = job.baseline.uuid.hex if job.baseline else ""
        self.images: dict[tuple[str, str], tuple[ReviewShot, str]] = {}
        if not job.baseline or settings.REVIEW_ALLOWED_EXTERNAL_HOSTS or job.attempts > 1:
            return
        previous = (
            ReviewJob.objects.filter(
                Q(draft=job.baseline) | Q(baseline=job.baseline),
                domain=job.domain,
                status=ReviewJob.Status.DONE,
                render_profile=job.render_profile,
            )
            .order_by("-finished_at")
            .first()
        )
        if previous is None:
            return
        side = "draft" if previous.draft_id == job.baseline_id else "baseline"
        for shot in ReviewShot.objects.select_related("page").filter(
            page__job=previous, page__processed=True, status=ReviewShot.ShotStatus.OK
        ):
            self.images[shot.page.url, shot.device] = (shot, side)

    def render(self, revision_key: str, url: str, device: str) -> RenderResult:
        if revision_key == self.key and (entry := self.images.get((url, device))):
            image = read_image(*entry)
            if image:
                return RenderResult(png=image, status=200)
        return self.inner.render(revision_key, url, device)

    def close(self) -> None:
        self.inner.close()
