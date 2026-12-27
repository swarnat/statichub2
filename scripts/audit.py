"""Lokale und CI-Prüfung mit einer versionsgebundenen Pillow-Ausnahme."""

import runpy
import sys
from importlib.metadata import version


def audit_arguments(pillow: str) -> list[str]:
    # GHSA-rr9w-vmjp-9cg9 betrifft ImageMath, das StaticHub nicht verwendet.
    # Bei jeder anderen Version wieder sämtliche Befunde prüfen.
    if pillow == "13.0.0":
        return ["--ignore-vuln", "CVE-2026-137940"]
    return []


if __name__ == "__main__":
    args = audit_arguments(version("pillow"))
    if args:
        sys.stderr.write(f"Ausnahme für Pillow 13.0.0: {args[-1]} (ImageMath)\n")
    sys.argv[1:] = args
    runpy.run_module("pip_audit", run_name="__main__", alter_sys=True)
