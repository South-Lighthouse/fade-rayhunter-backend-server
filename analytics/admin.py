from django import forms
from django.contrib import admin, messages
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.html import format_html

from sensors.models import Sensor

from .models import AnalysisRun
from .modules.alert_analysis import VERSION as ALERT_ANALYSIS_VERSION
from .modules.am04 import __version__ as NAS_SECURITY_VERSION
from .modules.dataset_integrity import VERSION as DATASET_INTEGRITY_VERSION
from .modules.rrc_security_analysis import VERSION as RRC_SECURITY_VERSION
from .tasks import (
    run_alert_analysis,
    run_dataset_integrity,
    run_nas_security_analysis,
    run_rrc_security_analysis,
)

# One place to add a new module: label for the trigger form, its version
# (stored on the AnalysisRun for provenance), and the Celery task that runs
# it. See analytics/models.py's HEADLINE_METRICS for the matching
# dashboard/changelist display entry a new module should also get.
MODULE_REGISTRY = {
    "dataset_integrity": {
        "label": "AM-01 — Dataset completeness & ingestion integrity",
        "version": DATASET_INTEGRITY_VERSION,
        "task": run_dataset_integrity,
    },
    "alert_analysis": {
        "label": "AM-02 — RayHunter alert inventory & classification",
        "version": ALERT_ANALYSIS_VERSION,
        "task": run_alert_analysis,
    },
    "rrc_security_analysis": {
        "label": "AM-03 — RRC security algorithm analysis vs. RayHunter",
        "version": RRC_SECURITY_VERSION,
        "task": run_rrc_security_analysis,
    },
    "nas_security_analysis": {
        "label": "AM-04 — NAS security & rejection analysis",
        "version": NAS_SECURITY_VERSION,
        "task": run_nas_security_analysis,
    },
}
MODULE_CHOICES = [(key, cfg["label"]) for key, cfg in MODULE_REGISTRY.items()]

# Modules needing the extra date-window fields below (AM-02's explicit
# monitoring/plausibility window -- see docs/analytics_setup.md). AM-03
# needs the same window since it runs AM-02 internally.
MODULES_WITH_DATE_WINDOW = {"alert_analysis", "rrc_security_analysis"}

# AM-04 uses a single cutoff date (plus optional, here-omitted year bounds
# that it defaults sensibly from the cutoff's own year) instead of AM-02/
# 03's four-date window -- a different scope shape, not a bigger/smaller
# version of the same one.
MODULES_WITH_CUTOFF = {"nas_security_analysis"}


class TriggerRunForm(forms.Form):
    module_name = forms.ChoiceField(choices=MODULE_CHOICES)
    all_active_sensors = forms.BooleanField(required=False, initial=True, label="All active sensors")
    sensors = forms.ModelMultipleChoiceField(
        queryset=Sensor.objects.order_by("slug"),
        required=False,
        widget=forms.SelectMultiple(attrs={"size": 12}),
        help_text="Ignored if \u201cAll active sensors\u201d is checked.",
    )
    start = forms.DateField(
        required=False, help_text="Monitoring window start (AM-02 only). Half-open: included."
    )
    end = forms.DateField(
        required=False, help_text="Monitoring window end (AM-02 only). Half-open: excluded."
    )
    plausible_start = forms.DateField(
        required=False,
        label="Plausible start",
        help_text="Earliest timestamp treated as plausible (AM-02 only) -- wider than start/end.",
    )
    plausible_end = forms.DateField(
        required=False,
        label="Plausible end",
        help_text="Latest timestamp treated as plausible (AM-02 only) -- wider than start/end.",
    )
    cutoff = forms.DateField(
        required=False,
        help_text="Pre/post-cutoff classification boundary (AM-04 only).",
    )

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("all_active_sensors") and not cleaned.get("sensors"):
            raise forms.ValidationError("Select at least one sensor, or check \u201cAll active sensors\u201d.")

        if cleaned.get("module_name") in MODULES_WITH_DATE_WINDOW:
            bounds = ["plausible_start", "start", "end", "plausible_end"]
            if any(cleaned.get(b) is None for b in bounds):
                raise forms.ValidationError(
                    "Start, end, plausible start and plausible end are all required for this module."
                )
            p, a, b, q = (cleaned[b] for b in bounds)
            if not p <= a < b <= q:
                raise forms.ValidationError(
                    "Require plausible_start \u2264 start < end \u2264 plausible_end."
                )

        if cleaned.get("module_name") in MODULES_WITH_CUTOFF and cleaned.get("cutoff") is None:
            raise forms.ValidationError("Cutoff date is required for this module.")
        return cleaned


@admin.register(AnalysisRun)
class AnalysisRunAdmin(admin.ModelAdmin):
    change_list_template = "analytics/analysisrun_changelist.html"
    list_display = [
        "module_name",
        "status",
        "sensor_count",
        "headline_metrics_display",
        "created_at",
        "finished_at",
        "triggered_by",
    ]
    list_filter = ["module_name", "status"]
    readonly_fields = [
        "module_name",
        "module_version",
        "status",
        "sensor_ids",
        "params",
        "triggered_by",
        "result",
        "error_message",
        "created_at",
        "started_at",
        "finished_at",
    ]

    def has_add_permission(self, request):
        # New runs are created via the "Run new analysis" view below, not
        # the generic admin add form (it needs to enqueue a Celery task).
        return False

    @admin.display(description="Sensors")
    def sensor_count(self, obj):
        return len(obj.sensor_ids or [])

    @admin.display(description="Headline metrics")
    def headline_metrics_display(self, obj):
        metrics = obj.headline_metrics
        if not metrics:
            return "—"
        return format_html(", ".join(f"{label}: {value}" for label, value in metrics))

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "trigger/",
                self.admin_site.admin_view(self.trigger_view),
                name="analytics_analysisrun_trigger",
            ),
        ]
        return custom + urls

    def trigger_view(self, request):
        if request.method == "POST":
            form = TriggerRunForm(request.POST)
            if form.is_valid():
                if form.cleaned_data["all_active_sensors"]:
                    sensors = list(Sensor.objects.filter(is_active=True).select_related("country"))
                else:
                    sensors = list(form.cleaned_data["sensors"].select_related("country"))
                sensor_ids = [s.pk for s in sensors]

                module_name = form.cleaned_data["module_name"]
                params = {}
                if module_name in MODULES_WITH_DATE_WINDOW:
                    params = {
                        "start": form.cleaned_data["start"].isoformat(),
                        "end": form.cleaned_data["end"].isoformat(),
                        "plausible_start": form.cleaned_data["plausible_start"].isoformat(),
                        "plausible_end": form.cleaned_data["plausible_end"].isoformat(),
                        "sensor_countries": {
                            s.pk: s.country.name if s.country else "Unassigned" for s in sensors
                        },
                    }
                elif module_name in MODULES_WITH_CUTOFF:
                    params = {
                        "cutoff": form.cleaned_data["cutoff"].isoformat(),
                        "scope": {
                            s.pk: s.country.name if s.country else "Unassigned" for s in sensors
                        },
                    }

                run = AnalysisRun.objects.create(
                    module_name=module_name,
                    module_version=MODULE_REGISTRY[module_name]["version"],
                    sensor_ids=sensor_ids,
                    params=params,
                    triggered_by=request.user,
                )
                MODULE_REGISTRY[module_name]["task"].delay(run.pk)
                messages.success(request, f"Analysis run #{run.pk} queued for {len(sensor_ids)} sensor(s).")
                return redirect(reverse("admin:analytics_analysisrun_changelist"))
        else:
            form = TriggerRunForm()

        context = {
            **self.admin_site.each_context(request),
            "title": "Run new analysis",
            "form": form,
        }
        return render(request, "analytics/trigger_run.html", context)
