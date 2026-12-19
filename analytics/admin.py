from django import forms
from django.contrib import admin, messages
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.html import format_html

from sensors.models import Sensor

from .models import AnalysisRun
from .modules.dataset_integrity import VERSION as DATASET_INTEGRITY_VERSION
from .tasks import run_dataset_integrity

MODULE_CHOICES = [
    ("dataset_integrity", "AM-01 — Dataset completeness & ingestion integrity"),
]


class TriggerRunForm(forms.Form):
    module_name = forms.ChoiceField(choices=MODULE_CHOICES)
    all_active_sensors = forms.BooleanField(required=False, initial=True, label="All active sensors")
    sensors = forms.ModelMultipleChoiceField(
        queryset=Sensor.objects.order_by("slug"),
        required=False,
        widget=forms.SelectMultiple(attrs={"size": 12}),
        help_text="Ignored if \u201cAll active sensors\u201d is checked.",
    )

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("all_active_sensors") and not cleaned.get("sensors"):
            raise forms.ValidationError("Select at least one sensor, or check \u201cAll active sensors\u201d.")
        return cleaned


@admin.register(AnalysisRun)
class AnalysisRunAdmin(admin.ModelAdmin):
    change_list_template = "analytics/analysisrun_changelist.html"
    list_display = [
        "module_name",
        "status",
        "sensor_count",
        "coverage_pct",
        "reconciliation_pct",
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

    @admin.display(description="Coverage %")
    def coverage_pct(self, obj):
        summary = obj.summary
        return summary.get("capture_coverage_pct") if summary else None

    @admin.display(description="Reconciliation %")
    def reconciliation_pct(self, obj):
        summary = obj.summary
        return summary.get("packet_reconciliation_pct") if summary else None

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
                    sensor_ids = list(Sensor.objects.filter(is_active=True).values_list("id", flat=True))
                else:
                    sensor_ids = [s.pk for s in form.cleaned_data["sensors"]]

                module_name = form.cleaned_data["module_name"]
                run = AnalysisRun.objects.create(
                    module_name=module_name,
                    module_version=DATASET_INTEGRITY_VERSION,
                    sensor_ids=sensor_ids,
                    triggered_by=request.user,
                )
                run_dataset_integrity.delay(run.pk)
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
