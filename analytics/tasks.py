import logging

from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(name="analytics.tasks.run_dataset_integrity")
def run_dataset_integrity(run_id):
    from .db import get_analytics_engine
    from .models import AnalysisRun
    from .modules.dataset_integrity import assess_dataset_integrity

    run = AnalysisRun.objects.get(pk=run_id)
    run.status = AnalysisRun.STATUS_RUNNING
    run.started_at = timezone.now()
    run.save(update_fields=["status", "started_at"])

    try:
        engine = get_analytics_engine()
        result = assess_dataset_integrity(engine, run.sensor_ids)
        run.result = result
        run.status = AnalysisRun.STATUS_DONE
    except Exception as exc:
        logger.exception("analytics: run %s (%s) failed", run_id, run.module_name)
        run.status = AnalysisRun.STATUS_FAILED
        run.error_message = str(exc)

    run.finished_at = timezone.now()
    run.save(update_fields=["status", "result", "error_message", "finished_at"])
