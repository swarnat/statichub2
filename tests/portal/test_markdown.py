"""Markdown der KI wird formatiert, ohne fremdes HTML oder Abrufe zuzulassen."""

import pytest

from apps.portal.templatetags.portal_markdown import markdown


def test_formatting():
    html = markdown(
        '# Frage\nZeile **eins**\nZeile `title="<b>"`\n\n- A\n- B\n\n```html\n<p>\n```\n\n'
        "|a|b|\n|-|-|\n|1|2|"
    )
    assert "<h4>Frage</h4>" in html
    assert "<strong>eins</strong><br>" in html
    assert "<code>title=&quot;&lt;b&gt;&quot;</code>" in html
    assert "<li>A</li>" in html
    assert "&lt;p&gt;" in html
    assert "<td>2</td>" in html


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "`x` <a href='javascript:alert(1)'>x</a>",
        "<div>\n<form action=/logout>\n</div>",
    ],
)
def test_html_stays_text(text):
    html = markdown(text)
    assert not any(tag in html for tag in ("<script", "<img", "<a ", "<div", "<form"))
    assert "&lt;" in html


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "/admin/", "//evil.example"],
)
def test_unsafe_and_relative_links_are_not_clickable(url):
    assert "<a " not in markdown(f"[Klick]({url})")
    assert "<a " not in markdown(f"[Klick][1]\n\n[1]: {url}")


def test_links_and_images():
    html = markdown('[Doku](https://example.org/?a="><b>) ![Bild](https://example.org/x.png)')
    assert 'target="_blank" rel="noopener noreferrer"' in html
    assert "<b>" not in html
    assert "<img" not in html


def test_deep_nesting_is_bounded():
    assert markdown(">" * 8000)
    assert markdown("[" * 8000)
