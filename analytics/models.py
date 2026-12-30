from django.conf import settings
from django.db import models

# Two headline summary fields to show per module, for the admin changelist
# and dashboard card -- keeps those generic across modules with different
# summary shapes instead of hardcoding AM-01-specific column names.
HEADLINE_METRICS = {
    "dataset_integrity": [
        ("Coverage %", "capture_coverage_pct"),
        ("Reconciliation %", "packet_reconciliation_pct"),
    ],
    "alert_analysis": [
        ("Alert entries", "alert_entries"),
        ("Detection events", "detection_events"),
    ],
    "rrc_security_analysis": [
        ("Discrepant sessions", "discrepant_sessions"),
        ("Shared count agreement %", "shared_count_agreement_pct"),
    ],
    "nas_security_analysis": [
        ("EEA0 commands", "eea0_commands"),
        ("Discrepant sessions", "discrepant_sessions"),
    ],
}


class AnalysisRun(models.Model):
    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_DONE, "Done"),
        (STATUS_FAILED, "Failed"),
    ]

    module_name = models.CharField(max_length=100)
    module_version = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    sensor_ids = models.JSONField(default=list)
    # Module-specific extra arguments (e.g. AM-02's date window and
    # sensor-country labels) -- kept generic rather than adding columns
    # per module.
    params = models.JSONField(default=dict, blank=True)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    result = models.JSONField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.module_name} ({self.status}) — {self.created_at:%Y-%m-%d %H:%M}"

    @property
    def summary(self):
        return (self.result or {}).get("summary")

    @property
    def headline_metrics(self):
        summary = self.summary
        if not summary:
            return []
        return [
            (label, summary.get(key))
            for label, key in HEADLINE_METRICS.get(self.module_name, [])
        ]
