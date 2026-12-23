"""Render-job dispatch that never orphans a QUEUED job (architecture P0-1).

The job row is committed before dispatch (the worker needs its id), so a
broker failure after that commit must not leave the row QUEUED forever with
nothing to run it. ``dispatch_render_job`` is the one place that rule lives:

- broker accepts  -> returns ``"queued"``
- broker fails / Celery disabled, sync fallback allowed (dev only) ->
  runs the render in-process behind a semaphore of 1 with a tracked task
  registry, returns ``"sync_fallback"`` (callers must not claim "queued")
- broker fails, no fallback -> marks the job FAILED, raises
  ``RenderDispatchError`` so the API can return 503 with the real state.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import settings
from app.models import RenderJobStatus

logger = logging.getLogger(__name__)

# Dev-only in-process fallback bounds (Team H caps, now Settings-backed):
# at most RENDER_SYNC_FALLBACK_CONCURRENCY FFmpeg renders inside the API
# process, at most RENDER_SYNC_FALLBACK_MAX_PENDING tracked fallback tasks;
# beyond that dispatch fails (job FAILED + RenderDispatchError -> 503)
# instead of spawning unbounded asyncio tasks / ffmpeg processes.
_fallback_semaphore = asyncio.Semaphore(settings.RENDER_SYNC_FALLBACK_CONCURRENCY)
_fallback_tasks: set[asyncio.Task] = set()


class RenderDispatchError(RuntimeError):
    """Dispatch failed and the job was marked FAILED (never left QUEUED)."""

    def __init__(self, render_job_id: uuid.UUID):
        super().__init__("Render queue unavailable")
        self.render_job_id = render_job_id


def _enqueue(task: Any, args: tuple) -> None:
    """Publish without broker retries so failure surfaces immediately."""
    apply_async = getattr(task, "apply_async", None)
    if callable(apply_async):
        apply_async(args=list(args), retry=False)
    else:
        task.delay(*args)


async def _mark_failed(render_job_id: uuid.UUID) -> None:
    from app.services.render_job_service import get_render_job_service

    await get_render_job_service().update_job_status(
        render_job_id,
        RenderJobStatus.FAILED,
        error_message="Render queue unavailable; job was not dispatched",
    )


async def _run_fallback(factory: Callable[[], Awaitable[Any]]) -> None:
    async with _fallback_semaphore:
        await factory()


def _start_fallback(factory: Callable[[], Awaitable[Any]]) -> None:
    task = asyncio.create_task(_run_fallback(factory))
    _fallback_tasks.add(task)

    def _done(done: asyncio.Task) -> None:
        _fallback_tasks.discard(done)
        if not done.cancelled() and done.exception() is not None:
            logger.error("Sync-fallback render failed: %s", done.exception())

    task.add_done_callback(_done)


async def dispatch_render_job(
    *,
    task: Any,
    args: tuple,
    render_job_id: uuid.UUID,
    fallback_factory: Callable[[], Awaitable[Any]] | None = None,
    celery_enabled: bool | None = None,
    sync_fallback: bool | None = None,
    mark_failed: Callable[[uuid.UUID], Awaitable[Any]] | None = None,
) -> str:
    """Dispatch ``task(*args)`` for ``render_job_id``; see module docstring."""
    if celery_enabled is None:
        celery_enabled = settings.CELERY_ENABLED
    if sync_fallback is None:
        sync_fallback = settings.RENDER_SYNC_FALLBACK
    try:
        if not celery_enabled:
            raise RuntimeError("Celery queue disabled")
        # apply_async is a blocking broker round-trip; keep it off the loop.
        await asyncio.to_thread(_enqueue, task, args)
        from app.core.outbox import mark_outbox_dispatched

        await mark_outbox_dispatched(render_job_id)
        return "queued"
    except Exception as exc:
        if (
            sync_fallback
            and fallback_factory is not None
            and len(_fallback_tasks) < settings.RENDER_SYNC_FALLBACK_MAX_PENDING
        ):
            logger.warning(
                "Render dispatch failed for job %s (%s); using bounded "
                "in-process fallback (dev only)",
                render_job_id,
                exc,
            )
            _start_fallback(fallback_factory)
            from app.core.outbox import mark_outbox_dispatched

            await mark_outbox_dispatched(render_job_id)
            return "sync_fallback"
        # No fallback: the committed QUEUED row must become FAILED, or it is
        # orphaned forever. Marking failure must not mask the dispatch error.
        try:
            await (mark_failed or _mark_failed)(render_job_id)
        except Exception:
            logger.exception(
                "Could not mark render job %s FAILED after dispatch failure",
                render_job_id,
            )
        from app.core.outbox import mark_outbox_failed

        await mark_outbox_failed(render_job_id, str(exc))
        raise RenderDispatchError(render_job_id) from exc


async def dispatch_preview_render(
    timeline_id: uuid.UUID,
    render_job_id: uuid.UUID,
    *,
    fallback_factory: Callable[[], Awaitable[Any]] | None = None,
) -> str:
    from app.workers.render_tasks import render_preview_job

    return await dispatch_render_job(
        task=render_preview_job,
        args=(str(timeline_id), str(render_job_id)),
        render_job_id=render_job_id,
        fallback_factory=fallback_factory,
    )


async def dispatch_export_render(
    timeline_id: uuid.UUID,
    render_job_id: uuid.UUID,
    preset_id: uuid.UUID | None,
    *,
    fallback_factory: Callable[[], Awaitable[Any]] | None = None,
) -> str:
    from app.workers.render_tasks import render_export_job

    return await dispatch_render_job(
        task=render_export_job,
        # "" = no preset (retry of a preset-less export); the worker parses
        # it back to None instead of crashing on UUID("None") and orphaning.
        args=(str(timeline_id), str(render_job_id), str(preset_id or "")),
        render_job_id=render_job_id,
        fallback_factory=fallback_factory,
    )
