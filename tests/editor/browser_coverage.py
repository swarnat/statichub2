"""JavaScript-Coverage aus echtem Chromium für die Sonar-Analyse in CI."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page

PORTAL_SCRIPTS = "apps/portal/static/portal"


@contextmanager
def portal_coverage(page: Page, name: str, script_name: str) -> Iterator[None]:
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
        # Istanbul benötigt den lokalen Quellpfad, nicht die URL des Testservers.
        source = (Path(__file__).resolve().parents[2] / PORTAL_SCRIPTS / script_name).as_uri()
        scripts = [
            {**script, "url": source}
            for script in result
            if urlsplit(script["url"]).path == f"/static/portal/{script_name}"
        ]
        if not scripts:
            raise RuntimeError(f"Keine Browser-Coverage für {script_name} erfasst.")
        output = Path(directory)
        output.mkdir(parents=True, exist_ok=True)
        (output / f"coverage-{name}.json").write_text(
            json.dumps({"result": scripts}), encoding="utf-8"
        )
