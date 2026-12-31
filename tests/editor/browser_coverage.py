"""JavaScript-Coverage aus echtem Chromium für die Sonar-Analyse in CI."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page

UPLOAD_SCRIPT = "apps/portal/static/portal/upload.js"


@contextmanager
def upload_coverage(page: Page, name: str) -> Iterator[None]:
    directory = os.environ.get("STATICHUB_JS_COVERAGE_DIR")
    if not directory:
        yield
        return

    session = page.context.new_cdp_session(page)
    session.send("Profiler.enable")
    session.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": True})
    try:
        yield
    finally:
        result = session.send("Profiler.takePreciseCoverage")["result"]
        session.send("Profiler.stopPreciseCoverage")
        session.detach()
        # c8 benötigt den lokalen Quellpfad, nicht die URL des Testservers.
        source = (Path(__file__).resolve().parents[2] / UPLOAD_SCRIPT).as_uri()
        scripts = [
            {**script, "url": source}
            for script in result
            if urlsplit(script["url"]).path == "/static/portal/upload.js"
        ]
        if not scripts:
            raise RuntimeError("Keine Browser-Coverage für upload.js erfasst.")
        output = Path(directory)
        output.mkdir(parents=True, exist_ok=True)
        (output / f"coverage-{name}.json").write_text(
            json.dumps({"result": scripts}), encoding="utf-8"
        )
