"""Tests für URL-Inventar und Analyse."""

from pathlib import Path

import pytest

from apps.releases.inventory import analyze_site, html_files, url_for_html_file


@pytest.mark.parametrize(
    ("relative", "url"),
    [
        ("index.html", "/"),
        ("kontakt/index.html", "/kontakt/"),
        ("impressum.html", "/impressum.html"),
        ("a/b/c.html", "/a/b/c.html"),
        ("a/./b/index.html", "/a/b/"),
    ],
)
def test_url_mapping(relative: str, url: str) -> None:
    assert url_for_html_file(relative) == url


def _site(tmp_path: Path, files: dict[str, str]) -> Path:
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return tmp_path


def test_html_files_sorted(tmp_path: Path) -> None:
    root = _site(tmp_path, {"b.html": "", "a/index.html": "", "x.css": "", "c.HTM": ""})
    assert [u for u, _ in html_files(root)] == ["/a/", "/b.html", "/c.HTM"]


def test_analysis_findings(tmp_path: Path) -> None:
    root = _site(
        tmp_path,
        {
            "index.html": (
                '<link rel="canonical" href="https://verein.example.de/">'
                '<meta property="og:url" content="https://verein.example.de/">'
                '<a href="https://verein.example.de/kontakt/">k</a>'
                '<a href="/kontakt/">relativ</a><a href="kontakt/">rel2</a>'
                '<script src="https://cdn.example.org/lib.js"></script>'
                '<script src="//cdn.example.org/b.js"></script>'
                '<img src="https://img.example.com/a.png">'
                '<form action="https://verein.example.de/api/x"></form>'
            ),
            "x/index.html": '<a href="https://cdn.example.org/y">y</a>',
        },
    )
    result = analyze_site(root, {"verein.example.de"})
    canonical = result["canonical"]
    assert isinstance(canonical, list)
    assert [c["url"] for c in canonical] == ["https://verein.example.de/"] * 2
    own = result["production_links"]
    assert {o["tag"] for o in own} == {"a", "form"}  # type: ignore[attr-defined]
    external = {e["host"]: e["count"] for e in result["external"]}  # type: ignore[attr-defined]
    assert external == {"cdn.example.org": 3, "img.example.com": 1}


def test_analysis_handles_empty_and_huge_files(tmp_path: Path) -> None:
    root = _site(tmp_path, {"index.html": ""})
    big = tmp_path / "big.html"
    big.write_bytes(b"<a href='https://x.example.org/'>" + b"a" * (6 * 1024 * 1024))
    result = analyze_site(root, set())
    assert result == {"canonical": [], "production_links": [], "external": []}


def test_analysis_caps_findings(tmp_path: Path) -> None:
    links = "".join(f'<a href="https://verein.example.de/{i}">x</a>' for i in range(300))
    root = _site(tmp_path, {"index.html": links})
    assert len(analyze_site(root, {"verein.example.de"})["production_links"]) == 200  # type: ignore[arg-type]
