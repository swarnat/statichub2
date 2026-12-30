"""Widerruft Gastzugänge, die an einen ersetzten Draft gebunden waren.

Ohne diesen Schritt würden sie mit dem Wegfall der Revisionsbindung wieder gültig.
"""

from django.db import migrations
from django.db.models import F
from django.utils import timezone


def revoke_superseded(apps, schema_editor):
    links = apps.get_model("previews", "ShareLink").objects.filter(revoked_at__isnull=True)
    current = links.filter(domain__draft_revision=F("revision")).values_list("pk", flat=True)
    links.exclude(pk__in=list(current)).update(revoked_at=timezone.now())


class Migration(migrations.Migration):
    dependencies = [("previews", "0001_initial")]

    operations = [migrations.RunPython(revoke_superseded, migrations.RunPython.noop)]
