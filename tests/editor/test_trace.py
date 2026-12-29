"""Protokollgrenzen und vertrauliche Anfragen."""

from django.urls import reverse

from apps.editor import trace
from apps.editor.models import EditRun
from apps.functions.crypto import generate_key


def test_debug_filters(client, site, data, settings, admin_client):
    url = reverse("portal:editor", args=[site.domain.uuid])
    client.post(url, {**data, "action": "start"})
    run = EditRun.objects.get()
    profile = site.text_profile
    profile.trace_mode = "off"
    trace.Trace(run, profile).finish()
    assert not run.traces.exists()
    profile.trace_mode = "debug"
    settings.SECRETS_KEY = generate_key()
    log = trace.Trace(run, profile)
    log.prepare(
        {
            "messages": [
                {"image_url": {"url": "private"}},
                {"content": "data:image/jpeg;base64,abcde"},
            ]
        },
        20,
        50,
    )
    log.response({"content": "test"}, {"prompt_tokens": 12, "completion_tokens": 9})
    log.finish()
    entry = run.traces.get()
    output = trace.export(entry, debug=True)
    assert "private" not in str(output)
    assert "abcde" not in str(output)
    assert log.factor == 1.15
    assert output["input"] == 12
    assert output["output"] == 9
    assert (
        "JSON herunterladen"
        in admin_client.get(reverse("admin:editor_editrun_changelist")).content.decode()
    )
    settings.SECRETS_KEY = ""
    log.finish()
    assert "Verschlüsselung" in run.traces.latest("pk").info["notice"]
    log.details = {"contents": "a" * (trace.MAX_DETAIL + 1)}
    log.finish()
    assert "ausgelassen" in run.traces.latest("pk").info["notice"]
    run.delete()
    log.finish()
