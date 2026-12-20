"""Vertrag zwischen Worker und netzlosem Browser."""

import json
import socket
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml

from apps.reviews import isolated
from apps.reviews.render import RenderResult
from apps.reviews.worker import playwright_renderer


def test_isolation() -> None:
    services = yaml.safe_load(Path("deploy/compose.yaml").read_text())["services"]
    browser = services["browser"]
    assert browser["network_mode"] == "none"
    assert browser["read_only"]
    assert browser["cap_drop"] == ["ALL"]
    assert "env_file" not in browser
    assert "env_file" not in services["review-worker"]
    assert "DATABASE_URL" not in browser["environment"]
    assert "releases:/data/releases:ro" in browser["volumes"]
    assert "releases:/data/releases:ro" in services["review-worker"]["volumes"]


def test_remote(settings: Any) -> None:
    settings.RENDER_SOCKET = "/ipc/render.sock"
    a, b = socket.socketpair()
    with a, b, b.makefile("rwb") as stream, patch.object(socket, "socket") as create:
        client = create.return_value.__enter__.return_value
        client.makefile.return_value = a.makefile("rwb")
        stream.write(b'[200,"",3]\nPNG[404,"missing",0]\n[200,"",-1]\n')
        stream.flush()
        with playwright_renderer({"rev": Path("/data/releases/artifacts/test")}) as renderer:
            assert renderer.render("rev", "/", "desktop").png == b"PNG"
            assert renderer.render("rev", "/", "mobile").error == "missing"
            with pytest.raises(ValueError, match="Bildgröße"):
                renderer.render("rev", "/", "desktop")
            renderer.close()
        client.connect.assert_called_once_with(settings.RENDER_SOCKET)
        assert b"/data/releases/artifacts/test" in stream.readline()


def test_handler() -> None:
    a, b = socket.socketpair()
    with (
        a,
        b,
        a.makefile("rwb") as stream,
        patch.object(isolated, "PlaywrightRenderer") as browser,
        patch.object(Path, "resolve", autospec=True, side_effect=lambda path, **_kw: path),
    ):
        browser.return_value.__enter__.return_value.render.return_value = RenderResult(
            png=b"PNG", status=200
        )
        isolated.send(stream, {"rev": "/data/releases/artifacts/test"})
        isolated.send(stream, ["rev", "/", "desktop"])
        a.shutdown(socket.SHUT_WR)
        isolated.Handler(b, None, MagicMock())
        assert browser.call_args.kwargs["sandbox"] is True
        assert stream.readline() == b'[200, "", 3]\n'
        assert stream.read(3) == b"PNG"


def test_sandbox_syscalls() -> None:
    rules = json.loads(Path("deploy/seccomp_profile.json").read_text())["syscalls"]
    fallback = next(rule for rule in rules if "clone3" in rule["names"])
    assert fallback["action"] == "SCMP_ACT_ERRNO"
    assert fallback["errnoRet"] == 38
    chroot = next(rule for rule in rules if "chroot" in rule["names"])
    assert chroot["action"] == "SCMP_ACT_ALLOW"
    assert not chroot["includes"]
