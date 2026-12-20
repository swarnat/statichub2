"""Übernimmt bisherige globale Artefakte pro Domain, ohne die Originale zu löschen."""

from typing import Any

from django.core.management.base import BaseCommand

from apps.releases import storage
from apps.releases.models import Revision


class Command(BaseCommand):
    help = "Kopiert globale Artefakte in den Speicher ihrer Domains."

    def handle(self, *_args: Any, **_options: Any) -> None:
        revisions = Revision.objects.values_list("domain__uuid", "uuid", "artifact_hash").order_by()
        for domain, revision, digest in revisions.iterator():
            storage.upgrade_artifact(domain, digest)
            storage.link_revision(domain, revision, digest)
