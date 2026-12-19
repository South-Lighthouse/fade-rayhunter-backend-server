from django.urls import reverse

from .models import AnalysisRun


def analytics_context(limit=5):
    """Context for the sensor dashboard's analysis-runs card -- mirrors the
    disk/radio-stats context builders in dashboard/* (see sensors.admin's
    dashboard_view)."""
    runs = list(AnalysisRun.objects.select_related("triggered_by")[:limit])
    return {
        "runs": runs,
        "trigger_url": reverse("admin:analytics_analysisrun_trigger"),
        "changelist_url": reverse("admin:analytics_analysisrun_changelist"),
    }
