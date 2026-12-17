"""Fixtures: eigener Release-Speicher pro Test."""

from pathlib import Path
from typing import Any

import pytest

from apps.domains.models import DeployToken, Domain


@pytest.fixture(autouse=True)
def release_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "releases"
    settings.RELEASE_ROOT = root
    settings.MIN_FREE_BYTES = 0
    return root


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="verein.example.de")


@pytest.fixture
def approval_domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de", mode=Domain.Mode.APPROVAL)


@pytest.fixture
def token(domain: Domain) -> tuple[DeployToken, str]:
    return DeployToken.issue(domain, "ci")
