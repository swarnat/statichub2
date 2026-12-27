import pytest

from scripts.audit import audit_arguments


def test_only_imagemath_is_exempt_for_pillow_13() -> None:
    assert audit_arguments("13.0.0") == ["--ignore-vuln", "CVE-2026-137940"]


@pytest.mark.parametrize("version", ["12.2.0", "13.0.0.post1", "13.0.1", "13.1.0", "14.0.0"])
def test_other_versions_require_full_audit(version: str) -> None:
    assert audit_arguments(version) == []
