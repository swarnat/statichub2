"""Besucheradressen für Begrenzungen."""

import pytest
from django.test import RequestFactory

from apps.core.network import request_visitor, visitor


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("2606:4700:1:2:aaaa::1", ("2606:4700:1:2::/64", True)),
        ("2606:4700:1:2:bbbb::9", ("2606:4700:1:2::/64", True)),
        ("::ffff:93.184.216.34", ("93.184.216.34", True)),
        ("10.0.0.5", ("10.0.0.5", False)),
        ("unsinn", ("", False)),
        ("", ("", False)),
    ],
)
def test_visitor(address: str, expected: tuple[str, bool]) -> None:
    assert visitor(address) == expected


def test_only_the_entry_of_the_own_proxy_counts() -> None:
    request = RequestFactory().get("/", headers={"X-Forwarded-For": "8.8.8.8, 93.184.216.34"})
    assert request_visitor(request) == ("93.184.216.34", True)
    assert request_visitor(RequestFactory().get("/")) == ("127.0.0.1", False)
