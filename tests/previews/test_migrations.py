"""Übergang von revisionsgebundenen zu domainweiten Gastzugängen."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.previews.models import ShareLink


@pytest.mark.django_db(transaction=True)
def test_superseded_links_stay_locked_after_migration() -> None:
    executor = MigrationExecutor(connection)
    latest = [node for node in executor.loader.graph.leaf_nodes() if node[0] == "previews"]
    old = [("previews", "0001_initial")]
    try:
        executor.migrate(old)
        # Übrige Apps bleiben auf ihrem aktuellen Stand, daher deren neueste Modelle verwenden.
        leaves = [n for n in executor.loader.graph.leaf_nodes() if n[0] != "previews"]
        apps = MigrationExecutor(connection).loader.project_state(leaves + old).apps
        domain = apps.get_model("domains", "Domain").objects.create(
            hostname="alt.example.de", draft_label="d-altalt"
        )
        revision_model = apps.get_model("releases", "Revision")
        revisions = [
            revision_model.objects.create(domain=domain, number=number, file_count=1, total_bytes=1)
            for number in (1, 2)
        ]
        domain.draft_revision = revisions[1]
        domain.save()
        links = apps.get_model("previews", "ShareLink").objects
        for revision in revisions:
            links.create(
                domain=domain,
                revision=revision,
                label=str(revision.number),
                lookup_prefix="pg_",
                token_hash=str(revision.number),
                expires_at=timezone.now() + timedelta(days=1),
            )
        MigrationExecutor(connection).migrate(latest)
        status = {link.label: link.status() for link in ShareLink.objects.all()}
        assert status == {"1": "revoked", "2": "ok"}
    finally:
        MigrationExecutor(connection).migrate(latest)
