#!/usr/bin/env python3
"""Kleiner Beispiel-Generator: erzeugt eine statische Website nach `_site/`.

Zeigt, dass StaticHub unabhängig von Generator und Ausgabeordner arbeitet.
Aufruf: python3 build.py [ausgabeordner]
"""

import html
import sys
from pathlib import Path

PAGES = {
    "": ("Startseite", "Willkommen im Beispiel-Shop."),
    "produkte": ("Produkte", "Unsere Produkte."),
    "impressum.html": ("Impressum", "Angaben nach § 5 TMG."),
}
NAV = [("/", "Start"), ("/produkte/", "Produkte"), ("/impressum.html", "Impressum")]


def render(title: str, body: str) -> str:
    nav = " ".join(f'<a href="{href}">{html.escape(label)}</a>' for href, label in NAV)
    return (
        '<!doctype html><html lang="de"><head><meta charset="utf-8">'
        f"<title>{html.escape(title)}</title>"
        '<link rel="stylesheet" href="/assets/site.css"></head>'
        f"<body><nav>{nav}</nav><h1>{html.escape(title)}</h1><p>{html.escape(body)}</p></body></html>"
    )


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "_site")
    for slug, (title, body) in PAGES.items():
        target = out / slug if slug.endswith(".html") else out / slug / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render(title, body), encoding="utf-8")
    (out / "assets").mkdir(exist_ok=True)
    (out / "assets" / "site.css").write_text("body{font-family:serif}nav a{margin-right:1rem}\n")
    print(f"{out}: {len(PAGES)} Seiten erzeugt")


if __name__ == "__main__":
    main()
