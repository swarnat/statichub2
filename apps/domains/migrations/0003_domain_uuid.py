import uuid

from django.db import migrations, models


def fill_uuids(apps, schema_editor):  # noqa: ANN001, ANN201, ARG001
    domain = apps.get_model("domains", "Domain")
    for row in domain.objects.filter(uuid__isnull=True):
        row.uuid = uuid.uuid4()
        row.save(update_fields=["uuid"])


class Migration(migrations.Migration):
    dependencies = [("domains", "0002_domain_draft_revision_domain_live_revision")]

    operations = [
        migrations.AddField("domain", "uuid", models.UUIDField(null=True, editable=False)),
        migrations.RunPython(fill_uuids, migrations.RunPython.noop),
        migrations.AlterField(
            "domain", "uuid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
        ),
    ]
