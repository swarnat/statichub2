"""Review-Jobs, Seitenergebnisse und Screenshots."""

from typing import ClassVar

from django.conf import settings
from django.db import models

from apps.domains.models import Domain
from apps.releases.models import Revision


class Device(models.TextChoices):
    DESKTOP = "desktop", "Desktop"
    MOBILE = "mobile", "Mobil"


class ReviewJob(models.Model):
    """Vergleich genau zweier Revisionen (Draft gegen Vergleichsbasis)."""

    class Status(models.TextChoices):
        QUEUED = "queued", "wartet"
        RUNNING = "running", "läuft"
        DONE = "done", "abgeschlossen"
        FAILED = "failed", "fehlgeschlagen"

    domain = models.ForeignKey(Domain, on_delete=models.PROTECT, related_name="review_jobs")
    draft = models.ForeignKey(Revision, on_delete=models.PROTECT, related_name="+")
    baseline = models.ForeignKey(
        Revision, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    total_pages = models.PositiveIntegerField(default=0)
    done_pages = models.PositiveIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    # Abstürze des Workers in Folge, ohne dass eine weitere Seite fertig wurde.
    crashes = models.PositiveSmallIntegerField(default=0)
    render_profile = models.CharField(max_length=64, blank=True)
    error = models.TextField(blank=True)
    expected_paths = models.JSONField(default=list, blank=True)
    expected_set_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    confirmed_unexpected = models.JSONField(default=list, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["draft", "baseline"],
                condition=models.Q(baseline__isnull=False),
                name="unique_review_pair",
            ),
            models.UniqueConstraint(
                fields=["draft"],
                condition=models.Q(baseline__isnull=True),
                name="unique_review_first_release",
            ),
        ]

    def __str__(self) -> str:
        base = self.baseline.number if self.baseline else "-"
        return f"Review {self.domain}: {base} → {self.draft.number}"


class ReviewPage(models.Model):
    """Ergebnis für eine URL."""

    class Change(models.TextChoices):
        NEW = "new", "neu"
        REMOVED = "removed", "entfernt"
        CHANGED = "changed", "geändert"
        UNCHANGED = "unchanged", "unverändert"
        FAILED = "failed", "fehlgeschlagen"
        COLLISION = "collision", "Kollision"

    job = models.ForeignKey(ReviewJob, on_delete=models.CASCADE, related_name="pages")
    url = models.CharField(max_length=1024)
    change_type = models.CharField(max_length=16, choices=Change.choices)
    redirect_to = models.CharField(max_length=1024, blank=True)
    struct = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    processed = models.BooleanField(default=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["job", "url"], name="unique_page_per_job")
        ]
        ordering: ClassVar[list[str]] = ["url"]

    def __str__(self) -> str:
        return f"{self.url} ({self.change_type})"


class ReviewShot(models.Model):
    """Screenshots und Pixelvergleich einer Seite für ein Gerät."""

    class ShotStatus(models.TextChoices):
        OK = "ok", "ok"
        FAILED = "failed", "fehlgeschlagen"
        SKIPPED = "skipped", "übersprungen"

    page = models.ForeignKey(ReviewPage, on_delete=models.CASCADE, related_name="shots")
    device = models.CharField(max_length=16, choices=Device.choices)
    status = models.CharField(max_length=16, choices=ShotStatus.choices)
    diff_pixels = models.PositiveBigIntegerField(default=0)
    diff_ratio = models.FloatField(default=0.0)
    baseline_path = models.CharField(max_length=300, blank=True)
    draft_path = models.CharField(max_length=300, blank=True)
    diff_path = models.CharField(max_length=300, blank=True)
    checksums = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["page", "device"], name="unique_shot_per_device")
        ]

    def __str__(self) -> str:
        return f"{self.page.url} ({self.device})"
