"""Formular-Warteschlange: Formulardienst und Zusteller gegen den echten Master."""

import json
import socket
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import Client, RequestFactory
from pytest_django.live_server_helper import LiveServer

from apps.domains.models import Domain
from apps.functions import crypto, deferred
from apps.functions.models import FunctionExecution, MailJob
from apps.nodes import courier as courier_module
from apps.nodes import gateway
from apps.nodes import queue as queue_module
from apps.nodes.client import Master
from apps.nodes.courier import Courier
from apps.nodes.files import write
from apps.nodes.models import Node
from apps.nodes.protocol import NODE_HEADER, ProtocolError, decode, encode
from apps.nodes.queue import Queue
from apps.nodes.sealing import Envelope, UnsealError, seal, unseal
from apps.nodes.sync_views import _site
from apps.releases.models import Revision
from tests.functions.conftest import GOOD, MAIL_CONFIG, mail_endpoint

from .conftest import SITE, publish

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.urls("tests.nodes.master_urls"),
]
PATH = "/api/contact"


class Setup:
    def __init__(self, tmp_path: Path, server: LiveServer, settings: Any, domain: Domain) -> None:
        self.domain, self.settings = domain, settings
        self.node, self.token = Node.issue("fra-1")
        self.host, self.port = server.thread.host, server.thread.port or 0
        self.queue = Queue(tmp_path / "queue")
        self.queue.prepare()
        settings.QUEUE_ROOT = str(tmp_path / "queue")
        settings.MASTER_HOST, settings.NODE_TOKEN = self.host, self.token
        self.master = Master(self.host, self.port, self.token, timeout=10)
        self.courier = Courier(self.master, self.queue)
        self.online()

    def online(self) -> None:
        self.settings.MASTER_PORT = self.port

    def offline(self) -> None:
        self.settings.MASTER_PORT = 1

    def sync(self) -> None:
        (site,) = decode(encode([_site(self.domain)]))
        self.queue.publish(site)
        self.courier.run()

    def post(self, data: Any = GOOD, path: str = PATH, **headers: str) -> HttpResponse:
        extra = {"Origin": f"https://{self.domain.hostname}", "X-StaticHub-Client": "192.0.2.7"}
        extra |= {k.replace("_", "-"): v for k, v in headers.items()}
        kind = extra.pop("Content-Type", "application/json")
        body = json.dumps(data) if kind == "application/json" else data
        request = RequestFactory().post("/x", body, content_type=kind, headers=extra)
        return gateway.submit(request, self.domain.uuid, path[1:])

    def waiting(self) -> list[Path]:
        return list(self.queue.entries())


@pytest.fixture
def node(
    tmp_path: Path,
    live_server: LiveServer,
    settings: Any,
    domain: Domain,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Setup]:
    settings.SECRETS_KEY = crypto.generate_key()
    monkeypatch.setattr(gateway, "_limits", gateway.RateLimit())
    admin = get_user_model().objects.create_superuser("chef")
    mail_endpoint(admin, domain, config={**MAIL_CONFIG, "redirect_to": "/danke/"})
    publish(domain, SITE)
    setup = Setup(tmp_path, live_server, settings, domain)
    setup.sync()
    yield setup
    setup.master.close()


def body(response: HttpResponse) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(response.content)
    return data


def test_nothing_is_stored_while_the_master_answers(node: Setup) -> None:
    response = node.post()
    assert response.status_code == 202
    assert MailJob.objects.get().message["reply_to"] == "ada@example.org"
    assert node.post({"name": "x"}).status_code == 422
    assert node.post(Origin="https://fremd.example").status_code == 403
    html = node.post(
        "email=a%40example.org&message=x",
        Content_Type="application/x-www-form-urlencoded",
        Accept="text/html",
    )
    assert (html.status_code, html["Location"]) == (303, "/danke/")
    assert node.waiting() == []


def test_outage_is_bridged_and_delivered_once(node: Setup) -> None:
    node.offline()
    response = node.post()
    assert response.status_code == 202
    ident = body(response)["execution_id"]
    html = node.post(
        "email=b%40example.org&message=zwei",
        Content_Type="application/x-www-form-urlencoded",
        Accept="text/html",
    )
    assert (html.status_code, html["Location"]) == (303, "/danke/")
    entries = node.waiting()
    assert len(entries) == 2
    stored = entries[0].read_bytes()
    assert b"ada@example.org" not in stored
    assert b"Hallo" not in stored
    assert entries[0].stat().st_mode & 0o777 == 0o600
    assert MailJob.objects.count() == 0

    node.courier.run()
    assert node.waiting() == []
    first, second = MailJob.objects.order_by("created_at")
    assert str(first.execution_id) == ident
    assert first.status == MailJob.Status.QUEUED
    assert "Hallo" in first.message["body"]
    assert "zwei" in second.message["body"]
    assert "angenommen am" in FunctionExecution.objects.get(execution_id=ident).detail
    # Ging nur die Bestätigung verloren, bleibt es bei einer Mail.
    node.master.deliver(stored)
    assert MailJob.objects.count() == 2


def test_lost_answer_does_not_send_twice(node: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    """Der Master hat die Eingabe angenommen, seine Antwort erreicht den Knoten nicht."""
    original = gateway._forward

    def lose(*args: Any, **kwargs: Any) -> HttpResponse:
        assert original(*args, **kwargs).status_code == 202
        raise gateway.UnansweredError("Verbindung getrennt")

    monkeypatch.setattr(gateway, "_forward", lose)
    assert node.post().status_code == 202
    assert node.post(Idempotency_Key="vom-client").status_code == 202
    assert len(node.waiting()) == 2
    node.courier.run()
    assert node.waiting() == []
    assert MailJob.objects.count() == 2


def test_errors_without_answer_of_django_are_bridged(
    node: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("Datenbank weg")

    with monkeypatch.context() as patch:
        patch.setattr(Node, "authenticate", broken)
        assert node.post().status_code == 202
        assert node.post(path="/api/unbekannt").status_code == 503
    assert len(node.waiting()) == 1
    # Ein widerrufener Knoten erhält eine endgültige Antwort und puffert nicht.
    node.node.revoke()
    assert node.post().status_code == 403
    assert len(node.waiting()) == 1
    node.courier.run()
    assert len(node.waiting()) == 1


def test_node_applies_the_same_checks(node: Setup) -> None:
    node.offline()
    assert node.post(Origin="https://fremd.example").status_code == 403
    assert body(node.post({"name": "x"}))["fields"]["email"] == "Pflichtfeld."
    assert node.post({**GOOD, "email": "keine"}).status_code == 422
    assert node.post({**GOOD, "extra": "x"}).status_code == 422
    assert node.post({**GOOD, "message": "x" * 70_000}).status_code == 413
    assert node.post(Idempotency_Key="x" * 129).status_code == 422
    assert node.post(path="/api/unbekannt").status_code == 503
    assert node.waiting() == []


def test_rate_limit_per_visitor(node: Setup) -> None:
    node.offline()
    codes = [node.post().status_code for _ in range(11)]
    assert codes == [202] * 10 + [429]
    assert node.post(X_StaticHub_Client="192.0.2.8").status_code == 202


def test_rate_limit_counts_an_ipv6_network_once(node: Setup) -> None:
    node.offline()
    codes = [
        node.post(X_StaticHub_Client=f"2606:4700:1:2::{number}").status_code
        for number in range(1, 12)
    ]
    assert codes == [202] * 10 + [429]


def test_rate_limit_window_and_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    limits = gateway.RateLimit()
    monkeypatch.setattr(gateway, "_MAX_CLIENTS", 2)
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now)
    first, second, third = (("a", "b", name) for name in "123")
    assert not limits.exceeded(first, 1)
    assert not limits.exceeded(second, 1)
    assert limits.exceeded(first, 1)
    # Voll: Der am längsten inaktive Besucher weicht, der aktive bleibt begrenzt.
    assert not limits.exceeded(third, 1)
    assert set(limits._seen) == {first, third}
    assert limits.exceeded(first, 1)
    monkeypatch.setattr(time, "monotonic", lambda: now + 61)
    assert not limits.exceeded(first, 1)


@pytest.mark.parametrize("limit", ["MAX_ENTRIES", "MAX_ENTRIES_PER_SITE", "MAX_BYTES"])
def test_full_queue_answers_503(node: Setup, monkeypatch: pytest.MonkeyPatch, limit: str) -> None:
    node.offline()
    assert node.post().status_code == 202
    monkeypatch.setattr(queue_module, limit, 1)
    assert node.post().status_code == 503
    assert len(node.waiting()) == 1


def test_parallel_requests_respect_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue_module, "MAX_ENTRIES", 1)
    original = write

    def slow(*args: Any, **kwargs: Any) -> None:
        time.sleep(0.05)
        original(*args, **kwargs)

    monkeypatch.setattr(queue_module, "write", slow)

    def add(_: int) -> bool:
        try:
            # Wie im Formulardienst: je Aufruf eine eigene Instanz
            Queue(tmp_path).add(uuid.uuid4(), uuid.uuid4(), b"{}")
        except queue_module.QueueError:
            return False
        return True

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(add, range(8))) == 1


def test_without_key_nothing_is_accepted(node: Setup, settings: Any) -> None:
    node.offline()
    assert node.post().status_code == 202
    settings.SECRETS_KEY = ""
    node.courier._key_at = None
    node.courier.run()
    # Der Master kann gerade nicht entschlüsseln, die Eingabe wartet weiter.
    assert len(node.waiting()) == 1
    assert node.post().status_code == 503


def rejected(node: Setup) -> MailJob:
    node.courier.run()
    assert node.waiting() == []
    job = MailJob.objects.get()
    assert job.status == MailJob.Status.FAILED
    assert "aber abgelehnt" in job.error
    return job


def test_rejected_entries_are_visible_in_the_portal(node: Setup) -> None:
    node.offline()
    node.post({**GOOD, "message": "<b>wichtig</b>"})
    Revision.objects.update(config_snapshot={})
    job = rejected(node)
    assert "nimmt keine verzögerten Eingaben an" in job.error
    assert "wichtig" in job.message["body"]


@pytest.mark.urls("config.urls")
def test_portal_shows_rejected_input(admin_client: Client, domain: Domain) -> None:
    MailJob.objects.create(
        execution_id=uuid.uuid4(),
        domain=domain,
        environment="production",
        path=PATH,
        status=MailJob.Status.FAILED,
        message={"rejected": True, "body": "<b>wichtig</b>"},
        error="abgelehnt",
    )
    page = admin_client.get(f"/domains/{domain.uuid}/functions/").content.decode()
    assert "Eingabe anzeigen" in page
    assert "&lt;b&gt;wichtig" in page


def test_largest_valid_input_fits(node: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    """JSON und Base64 vergrößern Emojis auf ein Vielfaches der angenommenen Anfrage."""
    names = [f"f{i}" for i in range(50)]
    snapshot = Revision.objects.get().config_snapshot
    (endpoint,) = snapshot["endpoints"]
    endpoint["config"] |= {"fields": names, "required_fields": [], "reply_to_field": ""}
    endpoint["max_body_bytes"] = 1_048_576
    Revision.objects.update(config_snapshot=snapshot)
    node.sync()
    node.offline()
    data = "&".join(f"{name}={'😀' * 5000}" for name in names)
    form = {"Content_Type": "application/x-www-form-urlencoded"}
    assert node.post(data.encode(), **form).status_code == 202
    monkeypatch.setattr(queue_module, "MAX_ENTRY_BYTES", 1000)
    assert node.post(data.encode(), **form).status_code == 503
    node.courier.run()
    assert node.waiting() == []
    assert MailJob.objects.get().status == MailJob.Status.QUEUED


def test_missing_revision_foreign_key_and_null_bytes(node: Setup, settings: Any) -> None:
    node.offline()
    node.post({**GOOD, "message": "a\0b"})
    job = rejected(node)
    assert "ab" in job.message["body"]
    job.delete()
    node.post({**GOOD, "message": "a\ud800b"})
    job = rejected(node)
    assert "a?b" in job.message["body"]
    job.delete()

    node.post()
    settings.SECRETS_KEY = crypto.generate_key()
    job = rejected(node)
    assert "nicht entschlüsselbar" in job.error
    assert job.message["body"] == ""
    job.delete()

    key = crypto.queue_private_key().public_key().public_bytes_raw()
    for content, reason in (
        ({"revision": str(uuid.uuid4()), "data": GOOD}, "nicht mehr vorhanden"),
        ({"revision": node.queue.rules(node.domain.uuid).revision, "data": 1}, "Format"),  # type: ignore[union-attr]
    ):
        ident = uuid.uuid4()
        data = seal(key, str(ident), str(node.domain.uuid), PATH, content)
        node.queue.add(node.domain.uuid, ident, data)
        job = rejected(node)
        assert reason in job.error
        job.delete()


def test_unknown_domain_and_expiry(
    node: Setup, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ident, site = uuid.uuid4(), uuid.uuid4()
    node.queue.add(site, ident, seal(node.queue.key(), str(ident), str(site), PATH, {}))
    node.courier.run()
    assert node.waiting() == []
    assert "gehört zu keiner Domain" in caplog.text
    node.queue.add(site, uuid.uuid4(), b"{}")
    monkeypatch.setattr(courier_module, "MAX_AGE", -1)
    node.courier.run()
    assert node.waiting() == []
    assert "14 Tagen" in caplog.text


def test_one_bad_entry_does_not_block_others(node: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    node.queue.add(node.domain.uuid, uuid.uuid4(), b"kaputt")
    node.offline()
    node.post()
    monkeypatch.setattr(courier_module, "_TIME_BUDGET", -1)
    node.courier.run()
    assert len(node.waiting()) == 2
    monkeypatch.undo()
    node.courier.run()
    assert [e.read_bytes() for e in node.waiting()] == [b"kaputt"]
    assert MailJob.objects.count() == 1


def test_unreachable_master_and_disk_errors_keep_entries(
    node: Setup, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    node.offline()
    node.post()
    courier = Courier(Master("127.0.0.1", 1, "x", timeout=1), node.queue)
    courier.run()
    courier.run()
    assert caplog.text.count("Eingaben bleiben liegen") == 1
    assert len(node.waiting()) == 1

    def broken(*_: object, **__: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(queue_module, "write", broken)
    assert node.post().status_code == 503
    monkeypatch.setattr(Path, "read_bytes", broken)
    node.courier.run()
    assert "Warteschlange nicht lesbar" in caplog.text


def test_stalled_master_ends_the_pass_quickly(node: Setup) -> None:
    node.offline()
    node.post()
    node.post()
    with socket.create_server(("127.0.0.1", 0)) as silent:
        master = Master("127.0.0.1", silent.getsockname()[1], "x", timeout=0.3)
        started = time.monotonic()
        Courier(master, node.queue).run()
        assert time.monotonic() - started < 2
    assert len(node.waiting()) == 2


def test_unreadable_rules_do_not_stop_forwarding(node: Setup, settings: Any) -> None:
    (Path(settings.QUEUE_ROOT) / "sites" / f"{node.domain.uuid}.json").write_text("{")
    assert body(node.post())["error"] == "no_release"


@pytest.mark.parametrize("path", ["queue/key", "queue/entries"])
def test_queue_endpoints_require_a_node(client: Client, node: Setup, path: str) -> None:
    send = client.get if path.endswith("key") else client.post
    assert send(f"/node/functions/{path}").status_code == 403
    assert send(f"/node/functions/{path}", headers={NODE_HEADER: "falsch"}).status_code == 403
    node.settings.NODES_ENABLED = False
    assert send(f"/node/functions/{path}", headers={NODE_HEADER: node.token}).status_code == 403


def test_envelope_binds_target_to_content(node: Setup) -> None:
    key = crypto.queue_private_key()
    ident, site = str(uuid.uuid4()), str(uuid.uuid4())
    data = seal(key.public_key().public_bytes_raw(), ident, site, PATH, {"a": 1})
    envelope = Envelope.load(data)
    assert unseal(envelope, key) == {"a": 1}
    for change in ({"path": "/api/x"}, {"domain": ident}, {"id": site}):
        changed_target = Envelope(**{**vars(envelope), **change})
        with pytest.raises(UnsealError):
            unseal(changed_target, key)
    raw = json.loads(data)
    for bad in ({"version": 2}, {"id": "x"}, {"path": 1}, {"sealed": "?"}, {"neu": 1}):
        changed = json.dumps({**raw, **bad}).encode()
        with pytest.raises(ProtocolError):
            Envelope.load(changed)
    assert deferred._note({}) == "Während eines Ausfalls angenommen"


def test_rules_contain_no_recipients_and_are_validated(node: Setup) -> None:
    data = encode([_site(node.domain)])
    assert b"info@shop.example.de" not in data
    assert b"Kontaktformular" not in data
    for old, new in (
        (b'"same_origin":true', b'"same_origin":"nein"'),
        (b'"path":"/api/contact"', b'"path":"/x"'),
        (b'"max_body_bytes":65536', b'"max_body_bytes":99999999'),
        (b'"kind":"email"', b'"kind":1'),
        (b'"fields":[', b'"fields":[1,'),
        (b'"forms":[', b'"forms":1,"x":['),
    ):
        assert old in data
        changed = data.replace(old, new)
        with pytest.raises(ProtocolError):
            decode(changed)
