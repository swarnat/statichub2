"""Schnittstelle für Knoten: Zugriff, Sollzustand, Dateien, Zertifikate und Funktionen."""

import json
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.http import HttpResponse
from django.test import Client
from django.utils import timezone

from apps.domains.models import Domain
from apps.functions import dispatch
from apps.nodes import certificates
from apps.nodes.models import Node
from apps.nodes.protocol import (
    NODE_HEADER,
    REVISION_HEADER,
    ProtocolError,
    Site,
    decode,
    digest,
    encode,
)
from apps.releases import storage

from .conftest import SITE, make_certificate, publish

pytestmark = pytest.mark.urls("config.node_urls")

HASH = "$2b$10$" + "a" * 53


@pytest.fixture
def auth(db: None) -> dict[str, str]:
    return {NODE_HEADER: Node.issue("fra-1")[1]}


def test_every_path_requires_active_token(client: Client, domain: Domain, auth: Any) -> None:
    revision = publish(domain, SITE)
    base = f"/node/v1/sites/{domain.uuid}"
    paths = [
        "/node/v1/state",
        f"{base}/artifacts/{revision.artifact_hash}",
        f"{base}/artifacts/{revision.artifact_hash}/file?path=index.html",
        f"{base}/certificate",
    ]
    for path in paths:
        assert client.get(path).status_code == 401
        assert client.get(path, headers={NODE_HEADER: "falsch"}).status_code == 401
    assert client.post("/node/v1/report").status_code == 401
    assert client.get(paths[0], headers=auth).status_code == 200
    Node.objects.get().revoke()
    for path in paths:
        assert client.get(path, headers=auth).status_code == 401


def test_state_lists_live_revision_and_supports_etag(
    client: Client, domain: Domain, auth: Any, settings: Any
) -> None:
    empty = Domain.objects.create(hostname="leer.example.de")
    revision = publish(domain, SITE)
    make_certificate(settings.CADDY_DATA_ROOT, domain.hostname)
    response = client.get("/node/v1/state", headers=auth)
    first, second = decode(response.content)
    assert (first.revision, first.artifact) == (str(revision.uuid), revision.artifact_hash)
    assert first.certificate
    assert second == Site(uuid=str(empty.uuid), hostname="leer.example.de")
    again = client.get(
        "/node/v1/state", headers={**auth, "If-None-Match": response.headers["ETag"]}
    )
    assert again.status_code == 304
    assert Node.objects.get().offered_state == digest(response.content)


def test_drafts_and_old_revisions_are_not_available(
    client: Client, domain: Domain, auth: Any
) -> None:
    old = publish(domain, SITE)
    live = publish(domain, {"index.html": b"zwei"})
    domain.mode = Domain.Mode.APPROVAL
    domain.save()
    draft = publish(domain, {"index.html": b"geheim"})
    assert decode(client.get("/node/v1/state", headers=auth).content)[0].revision == str(live.uuid)
    base = f"/node/v1/sites/{domain.uuid}/artifacts"
    assert client.get(f"{base}/{live.artifact_hash}", headers=auth).json() == {
        "index.html": [4, digest(b"zwei")]
    }
    for revision in (old, draft):
        path = f"{base}/{revision.artifact_hash}"
        assert client.get(path, headers=auth).status_code == 404
        assert client.get(f"{path}/file?path=index.html", headers=auth).status_code == 404


def test_state_carries_access_only_while_enabled(client: Client, domain: Domain, auth: Any) -> None:
    domain.access_username = "kunde"
    domain.access_password_hash = HASH
    domain.save()
    (site,) = decode(client.get("/node/v1/state", headers=auth).content)
    assert (site.username, site.password_hash) == ("", "")
    domain.access_enabled = True
    domain.save()
    (site,) = decode(client.get("/node/v1/state", headers=auth).content)
    assert (site.username, site.password_hash) == ("kunde", HASH)
    assert HASH not in repr(site)


def test_contradicting_live_pointer_never_unpublishes(
    client: Client, domain: Domain, auth: Any
) -> None:
    revision = publish(domain, SITE)
    storage.live_path(domain.uuid).unlink()
    assert client.get("/node/v1/state", headers=auth).status_code == 503
    manifest = f"/node/v1/sites/{domain.uuid}/artifacts/{revision.artifact_hash}"
    assert client.get(manifest, headers=auth).status_code == 503
    storage.set_live_pointer(domain.uuid, uuid.uuid4())
    assert client.get("/node/v1/state", headers=auth).status_code == 503


def test_file_stays_inside_the_live_artifact(client: Client, domain: Domain, auth: Any) -> None:
    artifact = publish(domain, {**SITE, "mit leer & ä.txt": b"x"}).artifact_hash
    other = Domain.objects.create(hostname="b.example.de")

    def get(site: Domain, path: str) -> Any:
        url = f"/node/v1/sites/{site.uuid}/artifacts/{artifact}/file"
        return client.get(url, {"path": path}, headers=auth)

    assert b"".join(get(domain, "css/a.css").streaming_content) == b"a{}"
    assert b"".join(get(domain, "mit leer & ä.txt").streaming_content) == b"x"
    for bad in ("", "css", "fehlt", "../x", "/etc/passwd"):
        assert get(domain, bad).status_code == 404
    assert get(other, "css/a.css").status_code == 404
    storage.live_path(domain.uuid).unlink()
    assert get(domain, "css/a.css").status_code == 503


def test_certificate_only_for_registered_domains(
    client: Client, domain: Domain, auth: Any, settings: Any
) -> None:
    path = f"/node/v1/sites/{domain.uuid}/certificate"
    assert client.get(path, headers=auth).status_code == 404
    make_certificate(settings.CADDY_DATA_ROOT, domain.hostname)
    response = client.get(path, headers=auth)
    assert b"PRIVATE KEY" in response.content
    assert response.headers["Cache-Control"] == "no-store"
    unknown = f"/node/v1/sites/{uuid.uuid4()}/certificate"
    assert client.get(unknown, headers=auth).status_code == 404


def test_newest_matching_certificate_wins(tmp_path: Path, settings: Any) -> None:
    root = settings.CADDY_DATA_ROOT
    assert certificates.bundle("a.example.de") is None
    make_certificate(root, "a.example.de", issuer="staging", age=5)
    new = make_certificate(root, "a.example.de", issuer="acme", age=1)
    bundle = certificates.bundle("a.example.de")
    assert bundle is not None
    assert bundle.startswith(new.rstrip())
    # Mitten in einer Erneuerung passt der Schlüssel nicht zum Zertifikat.
    other = root / "caddy/certificates/staging/a.example.de/a.example.de.key"
    (root / "caddy/certificates/acme/a.example.de/a.example.de.key").write_bytes(other.read_bytes())
    fallback = certificates.bundle("a.example.de")
    assert fallback is not None
    assert not fallback.startswith(new.rstrip())


def test_self_issued_certificate_is_never_distributed(settings: Any) -> None:
    root = settings.CADDY_DATA_ROOT
    make_certificate(root, "a.example.de", issuer="local", age=0)
    assert certificates.bundle("a.example.de") is None
    public = make_certificate(root, "a.example.de", issuer="acme", age=5)
    bundle = certificates.bundle("a.example.de")
    assert bundle is not None
    assert bundle.startswith(public.rstrip())


def test_report_updates_status(client: Client, auth: Any) -> None:
    def send(body: object) -> int:
        return client.post(
            "/node/v1/report", json.dumps(body), content_type="application/json", headers=auth
        ).status_code

    node = Node.objects.get()
    assert node.status == "new"
    state = digest(client.get("/node/v1/state", headers=auth).content)
    node.refresh_from_db()
    assert node.status == "syncing"
    assert send({"state": state, "problem": "Platte voll"}) == 204
    node.refresh_from_db()
    assert (node.status, node.applied_state) == ("problem", "")
    assert send({"state": state, "problem": ""}) == 204
    node.refresh_from_db()
    assert node.status == "current"
    invalid: tuple[object, ...] = (
        [],
        {"state": "x", "problem": ""},
        {"state": state},
        {"state": state, "problem": "x" * 20000},
    )
    for bad in invalid:
        assert send(bad) == 400
    node.last_seen_at = timezone.now() - timedelta(minutes=5)
    assert node.status == "offline"
    node.revoke()
    assert node.status == "revoked"


@pytest.mark.parametrize(
    "change",
    [
        {"hostname": "a.example.de {\n respond 200\n}"},
        {"hostname": "../x"},
        {"uuid": "../../etc"},
        {"artifact": ""},
        {"artifact": "../x"},
        {"revision": "x"},
        {"certificate": "../x"},
        {"unbekannt": "x"},
        {"hostname": 1},
        {"username": "kunde"},
        {"password_hash": HASH},
        {"username": "a b", "password_hash": HASH},
        {"username": "{$STATICHUB_NODE_TOKEN}", "password_hash": HASH},
        {"username": "kunde", "password_hash": "$2b$10$x\n}"},
    ],
)
def test_node_rejects_unsafe_state(change: dict[str, Any]) -> None:
    site = {
        "uuid": str(uuid.uuid4()),
        "hostname": "a.example.de",
        "revision": str(uuid.uuid4()),
        "artifact": "a" * 64,
        "certificate": "b" * 64,
    }
    assert decode(json.dumps({"version": 4, "sites": [site]}).encode())
    changed = json.dumps({"version": 4, "sites": [{**site, **change}]}).encode()
    with pytest.raises(ProtocolError):
        decode(changed)


def test_node_rejects_foreign_documents() -> None:
    site = Site(uuid=str(uuid.uuid4()), hostname="a.example.de")
    for data in (
        b"<html>",
        b"[]",
        b'{"version":3,"sites":[]}',
        b'{"version":4}',
        b'{"version":4,"sites":[1]}',
        encode([site, site]),
    ):
        with pytest.raises(ProtocolError):
            decode(data)


@pytest.mark.urls("config.urls")
def test_functions_accept_only_nodes(
    client: Client, domain: Domain, auth: Any, settings: Any
) -> None:
    auth[REVISION_HEADER] = str(publish(domain, SITE).uuid)
    path = f"/internal/node-functions/{domain.uuid}/api/kontakt"
    assert client.post(path).status_code == 403
    assert client.post(path, headers={NODE_HEADER: "falsch"}).status_code == 403
    assert client.post(path, headers=auth).json()["error"] == "not_found"
    unknown = f"/internal/node-functions/{uuid.uuid4()}/api/kontakt"
    assert client.post(unknown, headers=auth).json()["error"] == "unknown_domain"
    settings.NODES_ENABLED = False
    assert client.post(path, headers=auth).status_code == 403


@pytest.mark.urls("config.urls")
def test_functions_use_the_revision_served_by_the_node(
    client: Client, domain: Domain, auth: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, live = publish(domain, SITE), publish(domain, {"index.html": b"zwei"})
    domain.mode = Domain.Mode.APPROVAL
    domain.save()
    draft = publish(domain, {"index.html": b"geheim"})
    used: list[object] = []

    def handle(call: dispatch.Call) -> HttpResponse:
        used.append(call.revision_uuid)
        return HttpResponse()

    monkeypatch.setattr(dispatch, "handle", handle)
    path = f"/internal/node-functions/{domain.uuid}/api/kontakt"
    for revision in (old, live):
        served = {**auth, REVISION_HEADER: str(revision.uuid)}
        assert client.post(path, headers=served).status_code == 200
    assert used == [old.uuid, live.uuid]
    for value in (str(draft.uuid), str(uuid.uuid4()), "x", ""):
        denied = client.post(path, headers={**auth, REVISION_HEADER: value})
        assert denied.json()["error"] == "no_release"
