"""Simulierte Bild-API und Datenbankkontingente, ohne kostenpflichtige Aufrufe."""

import base64
import json
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.db import connections
from django.urls import reverse
from PIL import Image

from apps.domains.models import DomainMembership
from apps.editor import generation
from apps.editor.generation import generate_image, remaining
from apps.editor.image_api import ImageError, UncertainImageError, request_image
from apps.editor.media import list_media
from apps.editor.models import EditDraft, ImageGenerationProfile, ImageUsage, RepositoryCheck
from apps.functions.crypto import encrypt, generate_key


@pytest.fixture
def endpoint(settings, monkeypatch):
    settings.EDITOR_ENDPOINTS = ["https://images.example.org/v1"]
    settings.SECRETS_KEY = generate_key()
    connection = Mock()
    monkeypatch.setattr("http.client.HTTPSConnection", Mock(return_value=connection))
    stream = BytesIO()
    Image.new("RGB", (36, 32)).save(stream, "WEBP")
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps(
        {"data": [{"b64_json": base64.b64encode(stream.getvalue()).decode()}]}
    ).encode()
    return connection


@pytest.fixture
def draft(site, endpoint, data, client, settings):
    site.image_profile = ImageGenerationProfile.objects.create(
        name="test",
        model="test-model",
        endpoint=settings.EDITOR_ENDPOINTS[0],
        ciphertext=encrypt("dummy-key"),
    )
    site.images_per_job = 2
    site.images_per_month = 3
    site.save()
    url = reverse("portal:editor", args=[site.domain.uuid])
    assert "Verbleibende Bildanfragen: 2" in client.get(url).content.decode()
    assert client.post(url, {**data, "allow_images": "on"}).status_code == 302
    endpoint.request.assert_not_called()
    return EditDraft.objects.get()


def test_image_success(draft, site, endpoint, admin_client):
    key = uuid4()
    item = generate_image(draft, key, prompt="A landscape", filename="../Team Background")
    assert item.path.startswith("/media/team-background-")
    assert item.generated
    assert item.width == 36
    assert item.ready
    assert list_media(draft)[0]["source"] == "generated"
    assert remaining(site, draft) == 1
    call = endpoint.request.call_args
    assert call.args == ("POST", "/v1/images/generations")
    assert call.kwargs["headers"]["Authorization"] == "Bearer dummy-key"
    assert json.loads(call.kwargs["body"]) == {
        "model": "test-model",
        "prompt": "A landscape",
        "n": 1,
        "size": "auto",
        "quality": "auto",
        "output_format": "webp",
    }
    with pytest.raises(ImageError, match="bereits erfasst"):
        generate_image(draft, key, prompt="A landscape", filename="foo")
    assert endpoint.request.call_count == 1
    usage = ImageUsage.objects.get()
    assert "Erfolgreich" in str(usage)
    assert admin_client.get(reverse("admin:editor_imageusage_changelist")).status_code == 200
    draft.delete()
    assert ImageUsage.objects.get().draft is None
    site.images_per_month = 1
    assert remaining(site, None) == 0


def test_timeout_and_failures(draft, site, endpoint):
    endpoint.request.side_effect = TimeoutError
    with pytest.raises(UncertainImageError):
        generate_image(draft, uuid4(), prompt="A forest", filename="forest")
    assert ImageUsage.objects.get().status == "unknown"
    endpoint.request.side_effect = None
    endpoint.getresponse.return_value.status = 302
    with pytest.raises(ImageError, match="HTTP 302"):
        generate_image(draft, uuid4(), prompt="A forest", filename="forest")
    with pytest.raises(ImageError, match=r"Kontingent|kontingent"):
        generate_image(draft, uuid4(), prompt="A forest", filename="forest")
    assert endpoint.request.call_count == 2
    assert remaining(site, draft) == 0


def test_no_consent_or_rights(draft, endpoint):
    with pytest.raises(ImageError, match="Bildprompt"):
        generate_image(draft, uuid4(), prompt=" ", filename="")
    EditDraft.objects.update(allow_images=False)
    with pytest.raises(ImageError, match="deaktiviert"):
        generate_image(draft, uuid4(), prompt="A forest", filename="")
    EditDraft.objects.update(allow_images=True)
    DomainMembership.objects.update(can_edit_source=False)
    with pytest.raises(ImageError, match="Bearbeitungsrecht"):
        generate_image(draft, uuid4(), prompt="A forest", filename="")
    endpoint.request.assert_not_called()


def test_config_errors(draft, site, endpoint, settings):
    profile = site.image_profile
    profile.endpoint = "https://other.example.org"
    with pytest.raises(ImageError, match="Bildprofil"):
        request_image(profile, "test")
    profile.endpoint = "http://images.example.org"
    settings.EDITOR_ENDPOINTS = [profile.endpoint]
    with pytest.raises(ImageError, match="HTTPS"):
        request_image(profile, "test")
    profile.ciphertext = ""
    with pytest.raises(ImageError, match="HTTPS"):
        request_image(profile, "test")
    profile.output_format = "html"
    with pytest.raises(ImageError, match="Bildformat"):
        request_image(profile, "test")
    endpoint.request.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [
        b"invalid",
        b'{"data":[]}',
        b'{"data":[{"url":"https://other.example.org"}]}',
        b'{"data":[{"b64_json":""}]}',
        b"x" * 70000,
    ],
)
def test_bad_answer(body, draft, site, endpoint, settings):
    endpoint.getresponse.return_value.read.return_value = body
    settings.EDITOR_MEDIA_FILE_BYTES = 50
    with pytest.raises(ImageError, match=r"Antwort|Bild|bild"):
        generate_image(draft, uuid4(), prompt="Photo", filename="sample")
    assert ImageUsage.objects.get().status == "failed"
    assert not draft.media.exists()


def test_not_an_image(draft, endpoint):
    endpoint.getresponse.return_value.read.return_value = b'{"data":[{"b64_json":"ZmFrZQ=="}]}'
    with pytest.raises(ImageError, match="ungültig"):
        generate_image(draft, uuid4(), prompt="Photo", filename="sample")
    assert not draft.media.exists()


def test_stale_and_limits(draft, settings, endpoint):
    settings.EDITOR_MEDIA_COUNT = 0
    with pytest.raises(ImageError, match="Medienlimit"):
        generate_image(draft, uuid4(), prompt="Photo", filename="sample")
    settings.EDITOR_MEDIA_COUNT = 2
    RepositoryCheck.objects.all().delete()
    with pytest.raises(ImageError, match="Git-Stand"):
        generate_image(draft, uuid4(), prompt="Photo", filename="sample")
    endpoint.request.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_concurrent_reservations(draft, site):
    site.images_per_month = 1
    site.save()

    def attempt():
        try:
            generation._reserve(draft, uuid4())
        except ImageError:
            return False
        else:
            return True
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(attempt) for _ in range(2)]
        assert sum(job.result() for job in results) == 1
    assert ImageUsage.objects.count() == 1


def test_portal_image_request(draft, endpoint, site, client, data):
    url = reverse("portal:editor", args=[site.domain.uuid])
    data.update(version=draft.updated.isoformat(), action="generate", image_prompt="A mountain")
    assert "Bildgenerierung aktivieren" in client.post(url, data).content.decode()
    data.update(allow_images="on")
    assert (
        "englischen Bildprompt" in client.post(url, {**data, "image_prompt": ""}).content.decode()
    )
    result = client.post(url, data, HTTP_HX_REQUEST="true").content.decode()
    assert "Bildanfrage eingereiht" in result
    assert "in Bearbeitung" in result
    endpoint.request.assert_not_called()
    draft.refresh_from_db()
    data["version"] = draft.updated.isoformat()
    assert "läuft bereits" in client.post(url, data).content.decode()
    assert str(draft.image_request) == str(draft.image_request.call_id)
    assert generation.run_next_image()
    assert not generation.run_next_image()
    assert endpoint.request.call_count == 1
    draft.refresh_from_db()
    assert draft.image_request.prompt == ""
    assert draft.image_request.finished
    result = client.get(url).content.decode()
    assert "KI-generiert" in result
    assert "Verbleibende Bildanfragen: 1" in result


@pytest.mark.parametrize("change", ["draft", "profile"])
def test_stale_job(draft, site, endpoint, change):
    generation.enqueue_image(site, draft, "A mountain")
    if change == "draft":
        draft.save()
    else:
        site.image_profile.model = "new-model"
        site.image_profile.save()
    assert generation.run_next_image()
    endpoint.request.assert_not_called()
    assert not ImageUsage.objects.exists()
    draft.refresh_from_db()
    assert "verworfen" in draft.image_request.error
