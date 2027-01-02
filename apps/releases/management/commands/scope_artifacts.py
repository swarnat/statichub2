"""Übernimmt bisherige globale Artefakte pro Domain, ohne die Originale zu löschen."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.releases import blobs, storage
from apps.releases.archive import tree_hash
from apps.releases.models import Revision
from apps.releases.provenance import Provenance


class Command(BaseCommand):
    help = "Kopiert globale Artefakte in den Speicher ihrer Domains."

    def handle(self, *_args: Any, **_options: Any) -> None:
        revisions = Revision.objects.select_related("domain").order_by()
        provenance, checksums = Provenance(), blobs.Checksums()
        for revision in revisions.iterator(chunk_size=50):
            if not provenance.matches(revision):
                raise CommandError(
                    f"{revision.domain.hostname}: Original oder Herkunftsdaten "
                    f"zu Revision {revision.number} fehlen oder sind beschädigt."
                )
            domain = revision.domain.uuid
            storage.upgrade_artifact(domain, revision.artifact_hash)
            if revision.renderer_version:
                output = storage.artifact_path(domain, revision.artifact_hash)
                if tree_hash(blobs.manifest(output, checksums)) != revision.artifact_hash:
                    raise CommandError(
                        f"{revision.domain.hostname}: Ausgabe {revision.number} beschädigt."
                    )
            storage.link_revision(domain, revision.uuid, revision.artifact_hash)
