import logging

from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


def _run(run_id, compute):
    """Shared bookkeeping for analysis-module tasks: mark running, call
    `compute(run)` to get the result dict, mark done/failed. `compute`
    does the actual engine/module call so each task's kwargs stay specific
    to its own module."""
    from .models import AnalysisRun

    run = AnalysisRun.objects.get(pk=run_id)
    run.status = AnalysisRun.STATUS_RUNNING
    run.started_at = timezone.now()
    run.save(update_fields=["status", "started_at"])

    try:
        run.result = compute(run)
        run.status = AnalysisRun.STATUS_DONE
    except Exception as exc:
        logger.exception("analytics: run %s (%s) failed", run_id, run.module_name)
        run.status = AnalysisRun.STATUS_FAILED
        run.error_message = str(exc)

    run.finished_at = timezone.now()
    run.save(update_fields=["status", "result", "error_message", "finished_at"])


@shared_task(name="analytics.tasks.run_dataset_integrity")
def run_dataset_integrity(run_id):
    from .db import get_analytics_engine
    from .modules.dataset_integrity import assess_dataset_integrity

    def compute(run):
        return assess_dataset_integrity(get_analytics_engine(), run.sensor_ids)

    _run(run_id, compute)


@shared_task(name="analytics.tasks.run_alert_analysis")
def run_alert_analysis(run_id):
    from .db import get_analytics_engine
    from .modules.alert_analysis import assess_alerts

    def compute(run):
        params = run.params
        sensor_countries = {int(k): v for k, v in params["sensor_countries"].items()}
        return assess_alerts(
            get_analytics_engine(),
            sensor_ids=run.sensor_ids,
            sensor_countries=sensor_countries,
            start=params["start"],
            end=params["end"],
            plausible_start=params["plausible_start"],
            plausible_end=params["plausible_end"],
        )

    _run(run_id, compute)


@shared_task(name="analytics.tasks.run_rrc_security_analysis")
def run_rrc_security_analysis(run_id):
    from .db import get_analytics_engine
    from .modules.rrc_security_analysis import assess_rrc

    def compute(run):
        params = run.params
        sensor_countries = {int(k): v for k, v in params["sensor_countries"].items()}
        # am02_result intentionally omitted -- assess_rrc runs AM-02 fresh
        # itself by default, avoiding any staleness/version-mismatch risk
        # from reusing an older stored AM-02 AnalysisRun (the module's own
        # README: "caller must verify freshness" if you pass one in).
        return assess_rrc(
            get_analytics_engine(),
            sensor_ids=run.sensor_ids,
            sensor_countries=sensor_countries,
            start=params["start"],
            end=params["end"],
            plausible_start=params["plausible_start"],
            plausible_end=params["plausible_end"],
        )

    _run(run_id, compute)
