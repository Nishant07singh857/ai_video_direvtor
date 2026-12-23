"""
Celery configuration for isolated worker queues.
Separates render/GPU, AI analysis/training, and periodic maintenance workloads.

Reliability notes (architecture P0-2):
- ``task_acks_late`` + ``task_reject_on_worker_lost``: a task is only acked
  after it finishes, so a worker dying mid-render redelivers instead of
  silently losing the job. Task bodies must therefore be idempotent by
  render-job id (the render services key all state off the job row).
- Redis ``visibility_timeout`` (7800s) exceeds the hard time limit (7200s);
  the 3600s Redis default would redeliver a still-running 2h render to a
  second worker.
- Redis has no native dead-letter exchange (that is an AMQP feature), so
  failures are dead-lettered application-side: ``DeadLetterTask.on_failure``
  republishes a JSON record of the failed task to the ``dead_letter`` queue,
  where ``dead_letter_sink`` (maintenance worker) logs it durably. The
  authoritative failure record remains the RenderJob row (FAILED) plus the
  Celery result backend (FAILURE state, kept 24h).
- Beat schedule lives here; exactly ONE scheduler must run it. Production
  compose embeds beat in the single ``worker-maintenance`` replica
  (``--beat``); do not scale that service without moving beat out.
"""

import logging

from celery import Celery, Task
from celery.schedules import crontab
from celery.signals import worker_init, worker_shutdown
from kombu import Queue

from app.core.config import settings

logger = logging.getLogger(__name__)

DEAD_LETTER_QUEUE = "dead_letter"
DEAD_LETTER_TASK = "app.workers.render_tasks.dead_letter_sink"

WORKER_QUEUE_TOPOLOGY = {
    "render_gpu": {
        "purpose": "GPU/CPU FFmpeg preview and export transcodes",
        "concurrency_profile": "low-concurrency / high-VRAM",
        "tasks": [
            "app.workers.render_tasks.render_preview_job",
            "app.workers.render_tasks.render_export_job",
            "app.workers.render_tasks.batch_export_job",
        ],
    },
    "ai_analysis": {
        "purpose": "Media intelligence, Whisper ASR, visual embeddings, and model training",
        "concurrency_profile": "cpu-or-ai-accelerator",
        "tasks": [
            "app.workers.ai_tasks.analyze_media_ai_job",
            "app.workers.ai_tasks.train_model_registry_job",
        ],
    },
    "maintenance": {
        "purpose": "Stale cleanup, autosave snapshots, and storage housekeeping",
        "concurrency_profile": "io-background",
        "tasks": [
            "app.workers.render_tasks.cleanup_old_renders",
            "app.workers.render_tasks.retry_failed_renders",
            "app.workers.maintenance_tasks.autosave_timelines",
            "app.workers.maintenance_tasks.relay_outbox",
        ],
    },
}

# Create Celery app
celery_app = Celery(
    "ai_video_director",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=[
        "app.workers.render_tasks",
        "app.workers.ai_tasks",
        "app.workers.maintenance_tasks",
    ],
)

# Configuration
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_default_queue="maintenance",
    task_track_started=True,
    task_time_limit=7200,  # 2 hours max
    task_soft_time_limit=6600,  # 1h 50m soft limit
    # Ack only after completion; redeliver if the worker is lost mid-task.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_cancel_long_running_tasks_on_connection_loss=True,
    worker_prefetch_multiplier=1,  # One task at a time for heavy workers
    worker_max_tasks_per_child=10,  # Restart worker after 10 tasks
    result_expires=86400,  # Results expire after 24 hours
    broker_connection_retry_on_startup=True,
    # Fail fast on publish so the API can mark the job FAILED (dispatch.py)
    # instead of blocking the request on broker retries.
    task_publish_retry=False,
    broker_transport_options={"visibility_timeout": 7800},
    result_backend_transport_options={"visibility_timeout": 7800},
    task_queues=(
        Queue("render_gpu", routing_key="render_gpu"),
        Queue("ai_analysis", routing_key="ai_analysis"),
        Queue("maintenance", routing_key="maintenance"),
        Queue(DEAD_LETTER_QUEUE, routing_key=DEAD_LETTER_QUEUE),
    ),
    beat_schedule={
        "cleanup-old-renders-daily": {
            "task": "app.workers.render_tasks.cleanup_old_renders",
            "schedule": crontab(hour=3, minute=17),
            "kwargs": {"days": 30},
            "options": {"queue": "maintenance"},
        },
        "autosave-timelines-every-5-minutes": {
            "task": "app.workers.maintenance_tasks.autosave_timelines",
            "schedule": 300.0,
            "options": {"queue": "maintenance"},
        },
        "relay-outbox-every-minute": {
            "task": "app.workers.maintenance_tasks.relay_outbox",
            "schedule": 60.0,
            "options": {"queue": "maintenance"},
        },
        # retry_failed_renders is intentionally NOT scheduled: it is a
        # deliberate no-op until RenderJob gains a retry counter, and
        # scheduling a no-op hourly would only add noise. See render_tasks.
    },
)

# Explicit workload separation routes
celery_app.conf.task_routes = {
    task_name: {"queue": queue_name}
    for queue_name, cfg in WORKER_QUEUE_TOPOLOGY.items()
    for task_name in cfg["tasks"]
}
celery_app.conf.task_routes[DEAD_LETTER_TASK] = {"queue": DEAD_LETTER_QUEUE}


class DeadLetterTask(Task):
    """Base task: on final failure, publish a record to the dead-letter queue.

    The task itself still raises / is recorded FAILURE by Celery; this only
    adds a durable, inspectable copy of what failed. Never raises from
    ``on_failure`` — a dead broker must not mask the original failure.
    """

    abstract = True

    def on_failure(self, exc, task_id, args, kwargs, einfo):  # noqa: ANN001 - Celery API
        logger.error("Task %s[%s] failed: %s", self.name, task_id, exc)
        if self.name == DEAD_LETTER_TASK:
            return
        try:
            self.app.send_task(
                DEAD_LETTER_TASK,
                args=[
                    {
                        "task_name": self.name,
                        "task_id": str(task_id),
                        "args": [str(a) for a in (args or [])],
                        "kwargs": {str(k): str(v) for k, v in (kwargs or {}).items()},
                        "error_type": type(exc).__name__,
                        "error": str(exc)[:1000],
                    }
                ],
                queue=DEAD_LETTER_QUEUE,
                retry=False,
            )
        except Exception:  # broker down: original failure already logged
            logger.exception("Could not publish dead-letter record for %s", self.name)


@worker_init.connect
def init_worker(**kwargs):
    """Initialize worker resources."""
    ...


@worker_shutdown.connect
def shutdown_worker(**kwargs):
    """Cleanup worker resources."""
    ...
