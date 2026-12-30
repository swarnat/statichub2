"""Tests mit echtem Chromium: reproduzierbare Screenshots und echter Pixelvergleich."""

import io
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.releases.models import Revision
from apps.releases.services import UploadMeta, accept_upload, approve_draft
from apps.reviews import render, services
from apps.reviews.models import ReviewJob, ReviewShot
from apps.reviews.render import PlaywrightRenderer
from apps.reviews.worker import playwright_renderer, run_next_job
from tests.releases.helpers import make_zip

pytestmark = pytest.mark.browser

CSS = b"body{font-family:sans-serif;margin:0} nav{background:#eee;padding:10px} h1{color:#222}"


def page(title: str, nav: str, extra: str = "") -> bytes:
    return (
        f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>'
        f'<link rel="stylesheet" href="/style.css">{nav}<h1>{title}</h1>'
        f'<p style="height:1500px">Text zu {title}.</p>{extra}'
    ).encode()


def nav(extra: str = "") -> str:
    return f'<nav><a href="/">Start</a> <a href="/kontakt/">Kontakt</a>{extra}</nav>'


def files(nav_html: str, css: bytes = CSS, contact_extra: str = "") -> dict[str, bytes]:
    return {
        "index.html": page("Start", nav_html),
        "kontakt/index.html": page("Kontakt", nav_html, contact_extra),
        "impressum.html": page("Impressum", nav_html),
        "style.css": css,
    }


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, settings: Any) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.REVIEW_ROOT = tmp_path / "reviews"
    settings.MIN_FREE_BYTES = 0
    settings.REVIEW_GATE_ENABLED = False


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de", mode=Domain.Mode.APPROVAL)


@pytest.fixture
def reviewer(domain: Domain) -> Any:
    from django.contrib.auth import get_user_model  # noqa: PLC0415

    user = get_user_model().objects.create_user("rev", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_review=True)
    return user


def deploy(domain: Domain, content: dict[str, bytes]) -> Revision:
    token, _ = DeployToken.issue(domain, "ci")
    return accept_upload(token, io.BytesIO(make_zip(content)), UploadMeta()).revision


def review(domain: Domain, draft: Revision) -> ReviewJob:
    domain.refresh_from_db()
    job = services.enqueue_review(domain, draft)
    assert run_next_job(playwright_renderer)
    job.refresh_from_db()
    assert job.status == ReviewJob.Status.DONE, job.error
    return job


def shot_size(relative: str, settings: Any) -> tuple[int, int]:
    return Image.open(Path(settings.REVIEW_ROOT) / relative).size


def test_global_navigation_change_shows_additional_pages(
    domain: Domain, reviewer: Any, settings: Any
) -> None:
    live = deploy(domain, files(nav()))
    approve_draft(reviewer, domain, live, None)
    # Erwartet ist nur eine Änderung an /kontakt/, die Navigation ändert sich aber überall
    job = review(
        domain,
        deploy(
            domain,
            files(nav(' <a href="/neu/">Neu</a>'), contact_extra="<p>Neue Telefonnummer</p>"),
        ),
    )
    result = {p.url: p.change_type for p in job.pages.all()}
    assert result == {"/": "changed", "/impressum.html": "changed", "/kontakt/": "changed"}
    start = job.pages.get(url="/")
    assert start.struct["links"] == {"added": ["/neu/"], "removed": []}
    assert "text" in start.struct
    desktop = ReviewShot.objects.get(page=start, device="desktop")
    assert desktop.diff_pixels >= settings.REVIEW_MIN_DIFF_PIXELS
    assert desktop.diff_path
    services.set_expected_paths(reviewer, job, "/kontakt/")
    assert services.unexpected_urls(job) == ["/", "/impressum.html"]


def test_css_only_change_is_visible_with_unchanged_html(domain: Domain, reviewer: Any) -> None:
    approve_draft(reviewer, domain, deploy(domain, files(nav())), None)
    job = review(domain, deploy(domain, files(nav(), css=CSS.replace(b"#eee", b"#fc0"))))
    assert {p.change_type for p in job.pages.all()} == {"changed"}
    assert job.pages.get(url="/").struct == {"css_only": True}


def test_unchanged_site_is_reported_unchanged_and_screenshots_are_reproducible(
    domain: Domain, reviewer: Any, settings: Any
) -> None:
    approve_draft(reviewer, domain, deploy(domain, files(nav())), None)
    job = review(domain, deploy(domain, {**files(nav()), "unrelated.txt": b"x"}))
    assert {p.change_type for p in job.pages.all()} == {"unchanged"}
    shot = ReviewShot.objects.get(page__job=job, page__url="/", device="desktop")
    assert shot.diff_pixels == 0
    base = (Path(settings.REVIEW_ROOT) / shot.baseline_path).read_bytes()
    draft = (Path(settings.REVIEW_ROOT) / shot.draft_path).read_bytes()
    assert base == draft  # byte-gleich: gleicher Browser, gleiche Einstellungen


def test_full_page_desktop_and_mobile_sizes(domain: Domain, settings: Any) -> None:
    job = review(domain, deploy(domain, files(nav())))
    desktop = ReviewShot.objects.get(page__job=job, page__url="/", device="desktop")
    mobile = ReviewShot.objects.get(page__job=job, page__url="/", device="mobile")
    dw, dh = shot_size(desktop.draft_path, settings)
    mw, mh = shot_size(mobile.draft_path, settings)
    assert dw == 1280
    assert mw == 390
    assert dh > 1500
    assert mh > 1500


def test_external_resources_are_blocked_and_do_not_fail_the_page(domain: Domain) -> None:
    extra = '<script src="https://cdn.example.org/lib.js"></script><img src="https://img.example.org/a.png">'
    job = review(domain, deploy(domain, files(nav(), contact_extra=extra)))
    assert job.pages.get(url="/kontakt/").change_type == "new"


def test_review_host_serves_only_bound_revisions(tmp_path: Path) -> None:
    root = tmp_path / "rev"
    root.mkdir()
    (root / "index.html").write_text("<h1>ok</h1>")
    with PlaywrightRenderer({"abc": root}) as renderer:
        port = renderer._server.port  # type: ignore[union-attr]

        def fetch(host: str, path: str = "/") -> int:
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}", headers={"Host": f"{host}:{port}"}
            )
            try:
                with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
                    return int(response.status)
            except urllib.error.HTTPError as exc:
                return exc.code

        assert fetch("abc.localhost") == 200
        assert fetch("other.localhost") == 404  # nicht gebundene Revision
        assert fetch("abc.localhost", "/../../etc/passwd") == 404
        assert fetch("example.org") == 404
        result = renderer.render("abc", "/", "desktop")
        assert result.png is not None
        assert renderer.render("abc", "/gibts-nicht", "desktop").error.startswith("HTTP-Status 404")


def test_render_without_start_raises() -> None:
    renderer = PlaywrightRenderer({})
    with pytest.raises(RuntimeError, match="nicht gestartet"):
        renderer.render("x", "/", "desktop")


def red_png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (200, 200), (255, 0, 0)).save(out, "PNG")
    return out.getvalue()


def slow_images(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    original = render._Handler.do_GET

    def do_get(self: Any) -> None:
        if self.path.endswith(".png"):
            time.sleep(seconds)
        original(self)

    monkeypatch.setattr(render._Handler, "do_GET", do_get)


LAZY = '<img loading="lazy" width="200" height="200" src="{}.png">'
BACKGROUND = '<div style="width:200px;height:200px;background:url({}.png)"></div>'
# Seitenskript lädt das Bild erst, wenn sein Platz sichtbar wird.
OBSERVED = '<img width="200" height="200" data-src="{}.png">'
OBSERVER = """<script>
const seen = new IntersectionObserver(entries => entries.forEach(entry => {
  if (entry.isIntersecting) entry.target.src = entry.target.dataset.src;
}));
document.querySelectorAll("[data-src]").forEach(image => seen.observe(image));
</script>"""


@pytest.mark.parametrize("markup", [LAZY, BACKGROUND, OBSERVED])
def test_slow_images_are_part_of_the_shot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, markup: str
) -> None:
    count = 8
    for i in range(count):
        (tmp_path / f"{i}.png").write_bytes(red_png())
    body = "".join(f'<div style="height:900px">{markup.format(i)}</div>' for i in range(count))
    (tmp_path / "index.html").write_text(
        f'<!doctype html><body style="margin:0">{body}{OBSERVER}', encoding="utf-8"
    )
    slow_images(monkeypatch, 0.4)
    with PlaywrightRenderer({"abc": tmp_path}) as renderer:
        result = renderer.render("abc", "/", "desktop")
    assert result.png, result.error
    image = Image.open(io.BytesIO(result.png)).convert("RGB")
    assert [image.getpixel((100, i * 900 + 100)) for i in range(count)] == [(255, 0, 0)] * count


def test_image_timeout_fails_instead_of_an_incomplete_shot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    settings.REVIEW_PAGE_TIMEOUT_MS = 1500
    (tmp_path / "team.png").write_bytes(red_png())
    (tmp_path / "index.html").write_text(
        '<!doctype html><div style="height:9000px"></div><img loading="lazy" src="team.png">'
    )
    slow_images(monkeypatch, 4)
    with PlaywrightRenderer({"abc": tmp_path}) as renderer:
        result = renderer.render("abc", "/", "desktop")
    assert result.png is None
    assert "/team.png" in result.error


def test_missing_lazy_image_is_reported(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(
        '<!doctype html><div style="height:9000px"></div><img loading="lazy" src="weg.png">'
    )
    with PlaywrightRenderer({"abc": tmp_path}) as renderer:
        result = renderer.render("abc", "/", "desktop")
    assert result.png
    assert result.issues == ["HTTP 404 /weg.png"]
