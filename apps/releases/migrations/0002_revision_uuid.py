import uuid

from django.db import migrations, models


def fill_uuids(apps, schema_editor):  # noqa: ANN001, ANN201, ARG001
    revision = apps.get_model("releases", "Revision")
    for row in revision.objects.filter(uuid__isnull=True):
        # Revision ist im Modell unveränderlich, die Migration nutzt das Historienmodell.
        revision.objects.filter(pk=row.pk).update(uuid=uuid.uuid4())


class Migration(migrations.Migration):
    dependencies = [("releases", "0001_initial")]

    operations = [
        migrations.AddField("revision", "uuid", models.UUIDField(null=True, editable=False)),
        migrations.RunPython(fill_uuids, migrations.RunPython.noop),
        migrations.AlterField(
            "revision", "uuid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
        ),
    ]
