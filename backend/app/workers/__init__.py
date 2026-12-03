"""
Celery configuration for isolated worker queues (Phase 47).
Separates render/GPU, AI analysis/training, and periodic maintenance workloads.
"""

from celery import Celery
from celery.signals import worker_init, worker_shutdown

from app.core.config import settings

WORKER_QUEUE_TOPOLOGY = {
    "render_gpu": {
        "purpose": "GPU/CPU FFmpeg preview and export transcodes",
        "concurrency_profile": "low-concurrency / high-VRAM",
        "tasks": [
            "app.workers.render_tasks.render_preview_job",
            "app.workers.render_tasks.render_export_job",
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
        "purpose": "Stale cleanup and storage housekeeping",
        "concurrency_profile": "io-background",
        "tasks": [
            "app.workers.render_tasks.cleanup_old_renders",
            "app.workers.render_tasks.retry_failed_renders",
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
    worker_prefetch_multiplier=1,  # One task at a time for heavy workers
    worker_max_tasks_per_child=10,  # Restart worker after 10 tasks
    result_expires=86400,  # Results expire after 24 hours
    broker_connection_retry_on_startup=True,
)

# Explicit workload separation routes (Phase 47)
celery_app.conf.task_routes = {
    task_name: {"queue": queue_name}
    for queue_name, cfg in WORKER_QUEUE_TOPOLOGY.items()
    for task_name in cfg["tasks"]
}


@worker_init.connect
def init_worker(**kwargs):
    """Initialize worker resources."""
    ...


@worker_shutdown.connect
def shutdown_worker(**kwargs):
    """Cleanup worker resources."""
    ...
