"""Misst die Abdeckung eines Portalskripts im Chromium und schreibt sie als LCOV für SonarQube."""

from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "portal.lcov"


def start(page: Any) -> Any:
    session = page.context.new_cdp_session(page)
    session.send("Profiler.enable")
    session.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": True})
    return session


def line_hits(source: str, functions: list[dict[str, Any]]) -> dict[int, int]:
    """Eine Zeile gilt als ausgeführt, sobald ein Teil davon lief. Leerzeilen zählen nicht."""
    counts = [0] * len(source)
    # Innere Bereiche folgen auf äußere und überschreiben deren Zähler.
    for item in functions:
        for area in item["ranges"]:
            size = area["endOffset"] - area["startOffset"]
            counts[area["startOffset"] : area["endOffset"]] = [area["count"]] * size
    hits = {}
    offset = 0
    for number, line in enumerate(source.splitlines(keepends=True), 1):
        text = line.strip()
        if any(c.isalnum() for c in text) and not text.startswith("//"):
            hits[number] = max(
                counts[offset + i] for i, char in enumerate(line) if not char.isspace()
            )
        offset += len(line)
    return hits


def write(session: Any, script: Path) -> None:
    result = session.send("Profiler.takePreciseCoverage")["result"]
    functions = next(r["functions"] for r in result if r["url"].endswith(f"/{script.name}"))
    hits = line_hits(script.read_text(encoding="utf-8"), functions)
    lines = [f"DA:{number},{count}" for number, count in hits.items()]
    REPORT.write_text(
        "\n".join([f"SF:{script.relative_to(ROOT)}", *lines, "end_of_record", ""]),
        encoding="utf-8",
    )
