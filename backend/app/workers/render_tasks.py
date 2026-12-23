"""
Celery tasks for rendering operations.
These tasks run in background workers to perform preview and export renders.

Failure contract (architecture P0-2): a failed render RAISES. Returning a
``{"success": False}`` dict makes Celery record SUCCESS, defeating failure
alerting, the dead-letter hook, and any future retry policy. The RenderJob
row is marked FAILED before raising, so job state and task state agree.
"""

import asyncio
import logging
import os
import uuid
from datetime import UTC, datetime, timedelta

from celery import shared_task
from sqlalchemy import and_, select

from app.core import database
from app.models import RenderJob, RenderJobStatus
from app.services.export_service import get_export_service
from app.services.preview_service import get_preview_service
from app.services.render_job_service import get_render_job_service
from app.services.storage import get_storage_service
from app.workers import DeadLetterTask

logger = logging.getLogger(__name__)


class RenderTaskFailed(RuntimeError):
    """A render job finished in a failed state (task must record FAILURE)."""


async def _mark_job_failed(render_job_id: uuid.UUID, error: str) -> None:
    try:
        await get_render_job_service().update_job_status(
            render_job_id,
            RenderJobStatus.FAILED,
            error_message=error,
        )
    except Exception:
        logger.exception("Could not mark render job %s FAILED", render_job_id)


@shared_task(
    bind=True, base=DeadLetterTask, name="app.workers.render_tasks.render_preview_job"
)
def render_preview_job(self, timeline_id: str, render_job_id: str) -> dict:
    """Celery task to render a preview. Raises on failure."""
    return asyncio.run(
        _render_preview_job_async(uuid.UUID(timeline_id), uuid.UUID(render_job_id))
    )


async def _render_preview_job_async(
    timeline_id: uuid.UUID, render_job_id: uuid.UUID
) -> dict:
    """Async implementation of preview render."""
    try:
        result = await get_preview_service().execute_preview_render(render_job_id)
    except Exception as exc:
        await _mark_job_failed(render_job_id, str(exc))
        raise
    if not result.success:
        error = result.error or "Preview render failed"
        await _mark_job_failed(render_job_id, error)
        raise RenderTaskFailed(error)
    return {
        "success": True,
        "render_job_id": str(render_job_id),
        "output_storage_key": result.render_job.output_storage_key,
    }


@shared_task(
    bind=True, base=DeadLetterTask, name="app.workers.render_tasks.render_export_job"
)
def render_export_job(
    self, timeline_id: str, render_job_id: str, preset_id: str | None = None
) -> dict:
    """Celery task to render an export. Raises on failure."""
    return asyncio.run(
        _render_export_job_async(
            uuid.UUID(timeline_id),
            uuid.UUID(render_job_id),
            uuid.UUID(preset_id) if preset_id else None,
        )
    )


async def _render_export_job_async(
    timeline_id: uuid.UUID,
    render_job_id: uuid.UUID,
    preset_id: uuid.UUID | None,
) -> dict:
    """Async implementation of export render."""
    try:
        result = await get_export_service().execute_export_render(render_job_id)
    except Exception as exc:
        await _mark_job_failed(render_job_id, str(exc))
        raise
    if not result.success:
        error = result.error or "Export render failed"
        await _mark_job_failed(render_job_id, error)
        raise RenderTaskFailed(error)
    return {
        "success": True,
        "render_job_id": str(render_job_id),
        "output_storage_key": result.render_job.output_storage_key,
    }


@shared_task(
    base=DeadLetterTask, name="app.workers.render_tasks.cleanup_old_renders"
)
def cleanup_old_renders(days: int = 30, batch_size: int = 500) -> dict:
    """Periodic task to clean up old render files (bounded batch per run).

    Beat runs this daily; anything beyond ``batch_size`` is picked up by the
    next run instead of one unbounded select + giant transaction.
    """
    return asyncio.run(_cleanup_old_renders_async(days, batch_size))


async def _cleanup_old_renders_async(days: int, batch_size: int = 500) -> dict:
    """Async implementation of cleanup."""
    storage = get_storage_service()
    cutoff = datetime.now(UTC) - timedelta(days=days)
    batch_size = max(1, min(int(batch_size), 5000))

    async with database.async_session_maker() as db:
        result = await db.execute(
            select(RenderJob)
            .where(
                and_(
                    RenderJob.status.in_(
                        [RenderJobStatus.COMPLETED, RenderJobStatus.FAILED]
                    ),
                    RenderJob.created_at < cutoff,
                )
            )
            .order_by(RenderJob.created_at.asc())
            .limit(batch_size)
        )
        old_jobs = result.scalars().all()

        deleted_jobs = 0
        deleted_files = 0
        freed_bytes = 0

        for job in old_jobs:
            if job.output_storage_key:
                try:
                    # Size is best-effort (local files only); deletion goes
                    # through the storage abstraction so S3 keys delete too.
                    file_path = storage.get_path(job.output_storage_key)
                    if await asyncio.to_thread(os.path.exists, file_path):
                        freed_bytes += await asyncio.to_thread(
                            os.path.getsize, file_path
                        )
                    if await asyncio.to_thread(
                        storage.delete, job.output_storage_key
                    ):
                        deleted_files += 1
                except Exception:
                    logger.exception(
                        "Cleanup could not delete output for job %s", job.id
                    )
            await db.delete(job)
            deleted_jobs += 1

        await db.commit()

        return {
            "deleted_jobs": deleted_jobs,
            "deleted_files": deleted_files,
            "freed_bytes": freed_bytes,
            "batch_size": batch_size,
        }


@shared_task(
    base=DeadLetterTask, name="app.workers.render_tasks.retry_failed_renders"
)
def retry_failed_renders(max_retries: int = 0) -> dict:
    """Retained for task-name compatibility; automatic retries are disabled.

    There is no retry counter on RenderJob, so a periodic automatic retry
    would be unbounded. Retrying is an explicit user action until a
    ``retry_count`` column + bounded backoff lands. Not beat-scheduled.
    """
    return {
        "retried_jobs": 0,
        "reason": "automatic retries disabled; retry a job explicitly",
    }


@shared_task(
    base=DeadLetterTask, name="app.workers.render_tasks.batch_export_job"
)
def batch_export_job(job_id: str) -> dict:
    """Run one durable batch-export job. Raises on failure (row FAILED)."""
    from app.services.batch_export_service import run_batch_export_job

    return asyncio.run(run_batch_export_job(uuid.UUID(job_id)))


@shared_task(name="app.workers.render_tasks.dead_letter_sink")
def dead_letter_sink(record: dict) -> dict:
    """Consume dead-letter records (see DeadLetterTask) and log them durably.

    Deliberately NOT a DeadLetterTask: a failing sink must not republish
    itself. Consumed by the maintenance worker's ``dead_letter`` queue.
    """
    logger.error("Dead-letter task record: %s", record)
    return {"recorded": True, "task_name": record.get("task_name")}
