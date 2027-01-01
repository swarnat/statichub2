"""Vorher und Nachher lassen sich direkt im Portal vergleichen."""

import io
import re
from pathlib import Path
from typing import Any

import pytest
from django.contrib.staticfiles import finders
from django.urls import reverse
from django.utils import timezone
from PIL import Image, ImageDraw
from playwright.sync_api import Page, expect, sync_playwright

from apps.domains.models import DomainMembership
from apps.editor.models import EditReview, EditSuggestion
from apps.editor.runs import PARTIAL
from tests.editor.browser_coverage import portal_coverage
from tests.editor.test_harness import proposal, setup_run, start, url  # noqa: F401 - gemeinsame Fixtures


def png(color: str, height: int = 600) -> bytes:
    image = Image.new("RGB", (1280, height), "white")
    ImageDraw.Draw(image).rectangle((100, 100, 1180, 300), fill=color)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def add_shots(review: EditReview) -> EditReview:
    review.finished = timezone.now()
    review.pages = 2
    review.save()
    for device in ("desktop", "mobile"):
        review.shots.create(
            url="/",
            device=device,
            unexpected=False,
            pixels=9,
            before=png("navy", 800),
            after=png("orange"),
            difference=png("red"),
        )
    return review


@pytest.fixture
def report(proposal):  # noqa: F811 - pytest-Fixture
    return add_shots(proposal)


@pytest.fixture
def browser_report(client, url, data):  # noqa: F811
    """Der Browser prüft die gerenderte Oberfläche; der KI-Worker ist dafür nicht nötig."""
    run = start(client, url, data)
    run.state = run.State.READY
    run.dialog = [{"role": "assistant", "content": "Erledigt"}]
    run.save(update_fields=["state", "dialog"])
    suggestion = EditSuggestion.objects.create(
        run=run, turn=run.turn, changes={}, diff="", summary="Erledigt"
    )
    return add_shots(EditReview.objects.create(suggestion=suggestion))


def test_images_are_embedded(report, client, url, site):  # noqa: F811
    html = client.get(url).content.decode()
    shot = report.shots.first()
    for kind in ("before", "after", "difference"):
        link = reverse("portal:editor_shot", args=[site.domain.uuid, shot.pk, kind])
        assert f'src="{link}"' in html
    assert "style=" not in html  # die CSP sperrt Inline-Styles


def test_new_page_has_only_one_image(report, client, url):  # noqa: F811
    report.shots.all().delete()
    report.shots.create(url="/neu/", device="desktop", unexpected=False, after=png("orange"))
    html = client.get(url).content.decode()
    assert "Neue Seite /neu/" in html
    assert "data-compare-mode" not in html


def test_done_message_follows_the_browser_check(proposal, client, url):  # noqa: F811
    html = client.get(url).content.decode()
    assert "Ich bin fertig" in html
    assert "Browserprüfung läuft noch" in html
    assert 'hx-select-oob="#editor-done,#editor-head"' in html
    assert "Weitere Änderung" in html
    proposal.finished = timezone.now()
    proposal.save()
    assert "Vorher und Nachher vergleichen" in client.get(url).content.decode()
    shot = proposal.shots.create(
        url="/", device="desktop", unexpected=False, issues=["HTTP 404 /x.png"], after=b"png"
    )
    assert "neue Fehler gefunden" in client.get(url).content.decode()
    shot.delete()
    proposal.error = "Browserprüfung unterbrochen."
    proposal.save()
    assert "ist fehlgeschlagen" in client.get(url).content.decode()


def test_done_message_only_for_finished_work(proposal, client, url):  # noqa: F811
    run = proposal.suggestion.run
    run.dialog = [*run.dialog, {"role": "assistant", "content": PARTIAL}]
    run.save()
    html = client.get(url).content.decode()
    assert "Ich bin fertig" not in html
    assert "kann unvollständig sein" in html
    run.state = run.State.QUESTION
    run.save()
    assert 'editor-done" class' not in client.get(url).content.decode()


BASE = "http://localhost"


def serve(context: Any, pages: dict[str, Any]) -> None:
    """Vorab erzeugte Antworten samt CSP, damit der Browser keinen Live-Server braucht."""

    def fulfill(route: Any) -> None:
        response = pages.get(route.request.url.removeprefix(BASE))
        if response is None:
            route.fulfill(status=404)
            return
        body, headers = response
        route.fulfill(body=body, headers=headers)

    context.route("**/*", fulfill)


def _exercise_crop(page: Page) -> None:
    """Ausschnitt um die geänderten Zeilen 100 bis 300, oben und unten mit 80 Pixeln Rand."""
    compare = page.locator(".compare").first
    figure = compare.locator(".compare-after")
    full = figure.bounding_box()
    compare.get_by_role("button", name="Geänderte Stelle").click()
    expect(compare.get_by_role("button", name="Geänderte Stelle")).to_have_attribute(
        "aria-pressed", "true"
    )
    part = figure.bounding_box()
    assert full
    assert part
    assert part["height"] == pytest.approx(part["width"] * 361 / 1280, abs=2)
    image = compare.locator(".compare-after img").bounding_box()
    assert image
    assert part["y"] - image["y"] == pytest.approx(part["width"] * 20 / 1280, abs=2)
    compare.get_by_role("button", name="Ganze Seite").click()
    again = figure.bounding_box()
    assert again
    assert again["height"] == pytest.approx(full["height"], abs=1)


def _exercise_slider(page: Page) -> None:
    compare = page.locator(".compare").first
    expect(compare.locator(".compare-before img")).to_be_visible()
    view = compare.locator(".compare-view")
    after = compare.locator(".compare-after")
    view.scroll_into_view_if_needed()

    def clip() -> str:
        return str(after.evaluate("e => getComputedStyle(e).clipPath"))

    assert "50%" in clip()
    box = view.bounding_box()
    assert box
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 80)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 4, box["y"] + 80)
    page.mouse.up()
    assert "25%" in clip()
    compare.get_by_role("slider").press("End")
    assert "100%" in clip()
    compare.get_by_role("slider").press("Home")
    assert "0%" in clip()

    compare.get_by_role("button", name="Nebeneinander").click()
    assert clip() == "none"
    left = compare.locator(".compare-before").bounding_box()
    right = after.bounding_box()
    assert left
    assert right
    assert left["x"] + left["width"] <= right["x"]

    compare.get_by_role("button", name="Unterschiede").click()
    expect(compare.locator(".compare-difference img")).to_be_visible()
    expect(after).to_be_hidden()
    compare.get_by_role("button", name="Slider").click()
    expect(compare.get_by_role("button", name="Slider")).to_have_attribute("aria-pressed", "true")
    expect(compare.get_by_role("button", name="Unterschiede")).to_have_attribute(
        "aria-pressed", "false"
    )
    assert "0%" in clip()


def responses(client: Any, address: str) -> dict[str, Any]:
    html = client.get(address)
    pages = {address: (html.content, dict(html.items()))}
    for link in re.findall(r'src="([^"]+/editor/[^"]+)"', html.content.decode()):
        image = client.get(link)
        pages[link] = (image.content, dict(image.items()))
    for link in re.findall(r'(?:src|href)="(/static/[^"]+)"', html.content.decode()):
        path = finders.find(link.removeprefix("/static/"))
        assert path
        kind = "text/css" if link.endswith(".css") else "text/javascript"
        pages[link] = (Path(path).read_bytes(), {"Content-Type": kind})
    return pages


@pytest.mark.browser
def test_slider(browser_report, client, url):  # noqa: F811
    pages = responses(client, url)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context()
        serve(context, pages)
        page = context.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        with portal_coverage(page, "compare-slider", "compare.js"):
            page.goto(BASE + url)
            _exercise_slider(page)
            _exercise_crop(page)
            assert not errors

        plain = browser.new_context(java_script_enabled=False)
        serve(plain, pages)
        page = plain.new_page()
        page.goto(BASE + url)
        for kind in ("before", "after", "difference"):
            expect(page.locator(f".compare-{kind} img").first).to_be_visible()
        browser.close()


@pytest.mark.browser
def test_publish_from_page_header(live_server, browser_report, client, url, site):  # noqa: F811
    """Der Knopf im Seitenkopf sendet das Formular am Seitenende, samt Pflichtbestätigung."""
    browser_report.shots.update(unexpected=True)
    DomainMembership.objects.filter(domain=site.domain).update(can_publish_source=True)
    host = "admin.example.net"
    base = f"http://{host}:{live_server.thread.port}"
    sent: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=[f"--host-resolver-rules=MAP {host} 127.0.0.1"])
        page = browser.new_page()
        page.context.add_cookies(
            [{"name": "sessionid", "value": client.cookies["sessionid"].value, "url": base}]
        )
        page.on("request", lambda r: sent.append(r.post_data or "") if r.method == "POST" else None)
        page.goto(base + url)
        button = page.locator("#editor-head").get_by_role("button", name="Änderungen übernehmen")
        button.click()
        confirm = page.get_by_label("Ich bestätige die Änderungen außerhalb der Zielseite.")
        expect(confirm).to_be_focused()
        assert sent == []
        confirm.check()
        with page.expect_response(lambda response: response.request.method == "POST"):
            button.click()
        browser.close()
    assert len(sent) == 1
    assert "action=publish" in sent[0]
    assert "unexpected=yes" in sent[0]
