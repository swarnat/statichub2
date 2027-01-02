"""Texte aus ChurchTools dürfen auch bei `unsafe: true` nichts ausführen."""

import time

import pytest

from apps.releases.markdown import clean, title


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<script>alert(1)</script>", "alert(1)"),
        ("<<b>script>alert(1)", "< script>alert(1)"),
        ("<img src=x onerror=alert(1)", "< img src=x onerror=alert(1)"),
        ("<a href='x>y'>z</a>", "y'>z"),
        ("<!-- weg -->bleibt", "bleibt"),
        ("2 < 3 und <3", "2 < 3 und <3"),
        ("{{< raw >}}", "{ {< raw >}}"),
        ("{{{< raw >}}}", "{ { {< raw >}}}"),
        ("{<b>{% x %}}", "{ {% x %}}"),
        ("[x](javascript:alert)", "[x]"),
        ("[x](JavaScript:alert(1))", "[x] (JavaScript:alert(1))"),
        ("[x]( \n javascript:alert(1))", "[x] (\\\n javascript:alert(1))"),
        ("[x](&#106;avascript:a)", "[x]"),
        ("[x](data:text/html,1)", "[x]"),
        ("[x](<javascript:alert(1)>)", "[x]"),
        ("[x]\n\n[x]: javascript:alert(1)", "[x]\n\n[x] : javascript:alert(1)"),
        ("[x]: https://example.org", "[x]: https://example.org"),
        ("[x](https://example.org/a)", "[x](https://example.org/a)"),
        (
            "[x](/kontakt/) [m](mailto:a@example.org) [t](tel:1)",
            "[x](/kontakt/) [m](mailto:a@example.org) [t](tel:1)",
        ),
        ("<https://example.org> <a@example.org>", "https://example.org a@example.org"),
        ("eins\r\nzwei\u00a0drei", "eins\\\nzwei drei"),
        ("eins\n\\\nzwei", "eins\n\nzwei"),
        ("eins\\\n\n\n\nzwei\\", "eins\n\nzwei"),
        ("Liste\n• a\n• b\nEnde", "Liste\n\n- a\n- b\n\nEnde"),
        ("# Titel\nText", "# Titel\nText"),
        ("**a** **b**", "**a b**"),
        ("a\x00b", "ab"),
        ("\n\n", ""),
    ],
)
def test_clean(raw: str, expected: str) -> None:
    assert clean(raw) == expected


def test_title_is_one_line() -> None:
    assert title(" Ein \n <b>Titel</b>  {{x ") == "Ein Titel { {x"


@pytest.mark.parametrize("part", ["<a", "](", "]: x", "\n", "{", "[x](", "** **", "\\\n", "<<b>"])
def test_hostile_texts_take_linear_time(part: str) -> None:
    started = time.monotonic()
    clean(part * 200_000)
    assert time.monotonic() - started < 5
