"""Tests für Struktur- und Pixelvergleich."""

import io

import pytest
from PIL import Image

from apps.reviews.compare import compare_images, diff_structure, parse_structure


def png(
    color: tuple[int, int, int],
    size: tuple[int, int] = (50, 40),
    box: tuple[int, int, int, int] | None = None,
    box_color: tuple[int, int, int] = (0, 0, 0),
) -> bytes:
    image = Image.new("RGB", size, color)
    if box:
        image.paste(Image.new("RGB", (box[2] - box[0], box[3] - box[1]), box_color), box[:2])
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_parse_structure() -> None:
    html = """<html><head><title> Mein  Titel </title><style>p{color:red}</style></head>
    <body><nav><a href="/">Start</a><a href="/kontakt/">Kontakt</a></nav>
    <h1>Hallo Welt</h1><p>Erster   Absatz</p><script>var x = "geheim";</script>
    <form method="post" action="/api/contact"><input name="a"></form><form action="/suche"></form>
    <meta http-equiv="refresh" content="0; url=/neu/"></body></html>"""
    page = parse_structure(html)
    assert page.title == "Mein Titel"
    assert "Hallo Welt" in page.text
    assert "Erster Absatz" in page.text
    assert not any("geheim" in t or "color" in t for t in page.text)
    assert page.links == ["/", "/kontakt/"]
    assert page.forms == ["POST /api/contact", "GET /suche"]
    assert page.redirect_to == "/neu/"


def test_refresh_with_delay_is_not_a_redirect() -> None:
    assert parse_structure('<meta http-equiv="refresh" content="5; url=/x/">').redirect_to == ""


def test_diff_structure_reports_title_text_links_forms() -> None:
    old = parse_structure('<title>A</title><p>eins</p><a href="/a">a</a><form action="/x"></form>')
    new = parse_structure(
        '<title>B</title><p>zwei</p><a href="/b">b</a><form method="post" action="/x"></form>'
    )
    diff = diff_structure(old, new)
    assert diff["title"] == {"old": "A", "new": "B"}
    assert diff["text"] == ["-eins", "-a", "+zwei", "+b"]
    assert diff["links"] == {"added": ["/b"], "removed": ["/a"]}
    assert diff["forms"] == {"added": ["POST /x"], "removed": ["GET /x"]}


def test_diff_structure_equal_or_missing() -> None:
    page = parse_structure("<p>x</p>")
    assert diff_structure(page, parse_structure("<p>x</p>")) == {}
    assert diff_structure(None, page) == {}
    assert diff_structure(page, None) == {}


def test_diff_detects_redirect_change() -> None:
    old = parse_structure('<meta http-equiv="refresh" content="0;url=/a/">')
    new = parse_structure('<meta http-equiv="refresh" content="0;url=/b/">')
    assert diff_structure(old, new)["redirect"] == {"old": "/a/", "new": "/b/"}


def test_pixel_identical() -> None:
    result = compare_images(png((255, 255, 255)), png((255, 255, 255)), 8)
    assert result.pixels == 0
    assert result.ratio == 0.0
    assert Image.open(io.BytesIO(result.image)).size == (50, 40)


def test_pixel_small_change_counted() -> None:
    base = png((255, 255, 255))
    changed = png((255, 255, 255), box=(10, 10, 20, 15), box_color=(200, 0, 0))
    result = compare_images(base, changed, 8)
    assert result.pixels == 50
    assert result.ratio == pytest.approx(50 / 2000)


def test_pixel_tolerance_ignores_noise() -> None:
    assert compare_images(png((255, 255, 255)), png((252, 252, 252)), 8).pixels == 0
    assert compare_images(png((255, 255, 255)), png((200, 200, 200)), 8).pixels == 2000


def test_pixel_different_height_is_a_change() -> None:
    result = compare_images(
        png((255, 255, 255), size=(50, 40)), png((255, 255, 255), size=(50, 60)), 8
    )
    assert result.pixels == 50 * 20
    assert Image.open(io.BytesIO(result.image)).size == (50, 60)
