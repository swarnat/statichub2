"""Private Uploads, Prüfung im Worker und sichere URLs."""

from io import BytesIO
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from PIL import Image
from pypdf import PdfWriter
from pypdf.actions import JavaScript
from pypdf.generic import DictionaryObject, NameObject, TextStringObject

from apps.domains.models import Domain, DomainMembership
from apps.editor import inspect_media, media, worker
from apps.editor.models import EditDraft, EditMedia, RepositoryCheck


def picture(fmt: str = "PNG") -> bytes:
    output = BytesIO()
    Image.new("RGB", (32, 24)).save(output, fmt)
    return output.getvalue()


def pdf(*, script: bool = False) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(80, 100)
    if script:
        writer.add_open_action(JavaScript("void(0)"))
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.mark.parametrize(
    ("fmt", "mime"),
    [("JPEG", "image/jpeg"), ("GIF", "image/gif"), ("PNG", "image/png"), ("WEBP", "image/webp")],
)
def test_formats(fmt, mime):
    assert inspect_media.inspect_media(picture(fmt), mime) == (32, 24)


def test_pdf_validation():
    assert inspect_media.inspect_media(pdf(), "application/pdf") == (None, None)
    active_pdf = pdf(script=True)
    with pytest.raises(inspect_media.InvalidMediaError):
        inspect_media.inspect_pdf(active_pdf)
    with pytest.raises(inspect_media.InvalidMediaError):
        inspect_media.inspect_pdf(b"%PDF-1.6")


def test_dimensions(monkeypatch):
    monkeypatch.setattr(inspect_media, "MAX_PIXELS", 10)
    image = picture()
    with pytest.raises(inspect_media.InvalidMediaError):
        inspect_media.inspect_media(image, "image/png")


def test_private_media(client, site, data):
    url = reverse("portal:editor", args=[site.domain.uuid])
    uploads = [
        SimpleUploadedFile("Unser Team.PNG", picture()),
        SimpleUploadedFile("Broschüre.pdf", pdf()),
    ]
    assert client.post(url, {**data, "media": uploads}).status_code == 302
    draft = EditDraft.objects.get()
    photo, document = draft.media.order_by("pk")
    link = reverse("portal:editor_media", args=[site.domain.uuid, photo.pk])
    assert client.get(link).status_code == 404
    with pytest.raises(ValidationError):
        media.list_media(draft)
    assert worker.run_next_job()
    assert worker.run_next_job()
    assert not worker.run_next_job()
    assert str(photo).startswith("/media/unser-team-")
    response = client.get(link)
    assert response["Content-Type"] == "image/png"
    assert "no-store" in response["Cache-Control"]
    assert b"".join(response.streaming_content) == picture()
    download = client.get(reverse("portal:editor_media", args=[site.domain.uuid, document.pk]))
    assert "attachment" in download["Content-Disposition"]
    assert b"".join(download.streaming_content) == bytes(document.payload)
    html = client.get(url).content.decode()
    assert photo.path in html
    assert "PDF herunterladen" in html
    data.update(version=draft.updated.isoformat(), remove_media=document.pk)
    data[f"description_{photo.pk}"] = "Teamfoto"
    assert client.post(url, data).status_code == 302
    assert media.list_media(draft) == [
        {
            "url": photo.path,
            "original_name": "Unser Team.PNG",
            "description": "Teamfoto",
            "type": "image/png",
            "width": 32,
            "height": 24,
            "source": "upload",
        }
    ]
    other = Domain.objects.create(hostname="different.example.org")
    DomainMembership.objects.create(domain=other, user=draft.author, can_edit_source=True)
    assert (
        client.get(reverse("portal:editor_media", args=[other.uuid, photo.pk])).status_code == 404
    )
    account = User.objects.create_user("other")
    membership = DomainMembership.objects.create(
        domain=site.domain, user=account, can_edit_source=True
    )
    client.force_login(account)
    assert client.get(link).status_code == 404
    membership.can_edit_source = False
    membership.save()
    assert client.get(link).status_code == 403
    client.force_login(draft.author)
    draft.refresh_from_db()
    client.post(url, {"action": "discard", "version": draft.updated.isoformat()})
    assert not EditMedia.objects.exists()


def test_invalid_content(client, site, data):
    url = reverse("portal:editor", args=[site.domain.uuid])
    assert (
        client.post(
            url, {**data, "media": SimpleUploadedFile("fake.png", b"<html>", "image/png")}
        ).status_code
        == 302
    )
    assert worker.run_next_job()
    item = EditMedia.objects.get()
    assert item.error
    assert not item.payload
    assert (
        client.get(reverse("portal:editor_media", args=[site.domain.uuid, item.pk])).status_code
        == 404
    )
    assert "Prüfung fehlgeschlagen" in client.get(url).content.decode()


def test_limits(client, site, data, settings):
    url = reverse("portal:editor", args=[site.domain.uuid])

    def submit(*names: str) -> str:
        uploads = [SimpleUploadedFile(name, b"123") for name in names]
        return str(client.post(url, {**data, "media": uploads}).content.decode())

    assert "Erlaubt sind" in submit("test.svg")
    assert "bereits vorhanden" in submit("a.pdf", "a.pdf")
    settings.EDITOR_MEDIA_COUNT = 1
    assert "Zu viele" in submit("a.png", "b.png")
    settings.EDITOR_MEDIA_FILE_BYTES = 2
    assert "Dateilimit" in submit("a.pdf")
    settings.EDITOR_MEDIA_TOTAL_BYTES = 1
    assert "Gesamtlimit" in submit("a.pdf")
    assert not EditDraft.objects.exists()


def test_rollback_and_git_collision(client, site, data):
    url = reverse("portal:editor", args=[site.domain.uuid])
    client.post(url, {**data, "media": SimpleUploadedFile("a.png", picture())})
    item = EditMedia.objects.get()
    version = item.draft.updated.isoformat()
    data.update(version=version, instruction="Changed")
    result = client.post(url, {**data, f"description_{item.pk}": "x" * 301})
    assert "Medienbeschreibung" in result.content.decode()
    RepositoryCheck.objects.update(media_paths=[item.path])
    assert "Repository belegt" in client.post(url, data).content.decode()
    assert EditDraft.objects.get().updated.isoformat() == version
    assert EditDraft.objects.get().instruction != "Changed"
    with patch.object(media, "_claim", return_value=item):
        item.delete()
        assert media.check_next_media()


def test_request_size_before_multipart(client, site, settings):
    settings.EDITOR_MEDIA_TOTAL_BYTES = 1024
    url = reverse("portal:editor", args=[site.domain.uuid])
    res = client.post(url, {"media": SimpleUploadedFile("test.png", b"x" * 1100000)})
    assert res.status_code == 413
    assert not EditMedia.objects.exists()


def test_anonymous_upload_is_rejected_before_reading_it(site, settings):
    settings.EDITOR_MEDIA_TOTAL_BYTES = 1
    url = reverse("portal:editor", args=[site.domain.uuid])
    upload = {"media": SimpleUploadedFile("test.png", b"x" * 1100000)}
    response = Client(enforce_csrf_checks=True).post(url, upload)
    assert response.status_code == 302
    assert response["Location"].startswith("/login/")


def test_pdf_links():

    action = DictionaryObject(
        {
            NameObject("/S"): NameObject("/URI"),
            NameObject("/URI"): TextStringObject("https://example.org"),
        }
    )
    link = DictionaryObject({NameObject("/Subtype"): NameObject("/Link"), NameObject("/A"): action})
    inspect_media.check_annotation(link)
    action[NameObject("/URI")] = TextStringObject("file:///example")
    with pytest.raises(inspect_media.InvalidMediaError):
        inspect_media.check_annotation(link)
    action[NameObject("/S")] = NameObject("/Launch")
    with pytest.raises(inspect_media.InvalidMediaError):
        inspect_media.check_annotation(link)
    with pytest.raises(inspect_media.InvalidMediaError):
        inspect_media.check_annotation(DictionaryObject())


def test_reference_validation(client, site, data, settings):
    url = reverse("portal:editor", args=[site.domain.uuid])

    def submit(*names: str) -> str:
        files = [SimpleUploadedFile(name, picture()) for name in names]
        return str(client.post(url, {**data, "references": files}).content.decode())

    assert 'name="references"' not in client.get(url).content.decode()
    assert "keine Referenzbilder" in submit("test.png")
    site.text_profile.supports_vision = True
    site.text_profile.save()
    assert "JPEG, PNG und WebP" in submit("doc.pdf")
    assert "Höchstens 4" in submit(*["test.png"] * 5)
    settings.EDITOR_MEDIA_TOTAL_BYTES = len(picture()) - 1
    assert "Gesamtlimit" in submit("test.png")
    assert not EditDraft.objects.exists()
    settings.EDITOR_MEDIA_TOTAL_BYTES = 10000
    submit("wrong.jpg", "ok.png")
    draft = EditDraft.objects.get()
    with pytest.raises(ValidationError):
        media.reference_urls(draft)
    assert worker.run_next_job()
    assert worker.run_next_job()
    invalid, valid = draft.references.order_by("pk")
    assert invalid.error
    assert not invalid.payload
    assert str(valid) == "ok.png"
    assert "Prüfung fehlgeschlagen" in client.get(url).content.decode()
    data["version"] = draft.updated.isoformat()
    assert "Abgelehnte Dateien" in client.post(url, {**data, "action": "start"}).content.decode()
    assert client.post(url, {**data, "remove_reference": invalid.pk}).status_code == 302
    assert len(media.reference_urls(draft)) == 1
    draft.refresh_from_db()
    assert (
        client.post(url, {"action": "discard", "version": draft.updated.isoformat()}).status_code
        == 302
    )
    assert not type(valid).objects.exists()


def test_reference_formats():
    with pytest.raises(inspect_media.InvalidMediaError):
        inspect_media.reference_jpeg(b"pdf", "application/pdf")
    buf = BytesIO()
    Image.new("RGB", (4, 4)).save(
        buf, "PNG", save_all=True, append_images=[Image.new("RGB", (4, 4), "blue")]
    )
    animated = buf.getvalue()
    with pytest.raises(inspect_media.InvalidMediaError):
        inspect_media.reference_jpeg(animated, "image/png")
    assert inspect_media.reference_jpeg(picture("WEBP"), "image/webp").startswith(b"\xff\xd8")
