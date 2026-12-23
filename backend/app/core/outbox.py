"""Transactional outbox for render dispatch.

``stage_render_dispatch`` adds an ``OutboxEvent`` to the *same* session
that creates the ``RenderJob``, so job + dispatch intent commit (or roll
back) atomically.  The API then dispatches immediately as before and
marks the event dispatched/failed.  If the process dies between commit
and dispatch, the event stays ``pending`` and ``relay_pending_outbox``
(beat-scheduled maintenance task) re-dispatches it.  Re-dispatch is
safe: render execution claims QUEUED -> RUNNING atomically, so a
duplicate delivery cannot execute the same job twice.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.reliability import OutboxEvent

logger = logging.getLogger(__name__)

EVENT_RENDER_DISPATCH = "render.dispatch"


def stage_render_dispatch(db: AsyncSession, job: Any) -> OutboxEvent:
    """Stage the dispatch intent in the caller's transaction (no commit)."""
    if getattr(job, "id", None) is None:
        job.id = uuid.uuid4()
    kind = job.job_type.value if hasattr(job.job_type, "value") else str(job.job_type)
    event = OutboxEvent(
        event_type=EVENT_RENDER_DISPATCH,
        aggregate_id=str(job.id),
        payload={
            "kind": kind,
            "timeline_id": str(job.timeline_id) if job.timeline_id else None,
            "render_job_id": str(job.id),
            "preset_id": str(job.preset_id) if job.preset_id else None,
        },
        status="pending",
        attempts=0,
    )
    db.add(event)
    return event


async def _mark(job_id: uuid.UUID, status: str, error: Optional[str] = None) -> None:
    """Best-effort outbox state update; never breaks dispatch."""
    try:
        from app.core import database

        values: dict[str, Any] = {"status": status}
        if status == "dispatched":
            values["dispatched_at"] = datetime.now(timezone.utc)
        if error:
            values["last_error"] = error[:2000]
        async with database.async_session_maker() as db:
            await db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.aggregate_id == str(job_id),
                    OutboxEvent.event_type == EVENT_RENDER_DISPATCH,
                    OutboxEvent.status == "pending",
                )
                .values(**values)
            )
            await db.commit()
    except Exception as exc:
        logger.warning("Outbox mark %s for job %s failed: %s", status, job_id, exc)


async def mark_outbox_dispatched(job_id: uuid.UUID) -> None:
    await _mark(job_id, "dispatched")


async def mark_outbox_failed(job_id: uuid.UUID, error: str) -> None:
    await _mark(job_id, "failed", error)


async def relay_pending_outbox(
    *, limit: int = 50, older_than_seconds: float = 60.0
) -> dict[str, int]:
    """Re-dispatch pending render events older than the grace window.

    The grace window avoids racing the API request that is about to
    dispatch (and mark) the event itself.  Events whose job is no
    longer QUEUED (already running/finished/cancelled/failed) are
    closed out as dispatched -- the intent was fulfilled or moot.
    """
    from app.core import database
    from app.models import RenderJob, RenderJobStatus
    from app.workers.dispatch import (
        RenderDispatchError,
        dispatch_export_render,
        dispatch_preview_render,
    )

    cutoff = datetime.now(timezone.utc) - timedelta(seconds=older_than_seconds)
    async with database.async_session_maker() as db:
        events = (
            await db.execute(
                select(OutboxEvent)
                .where(
                    OutboxEvent.status == "pending",
                    OutboxEvent.event_type == EVENT_RENDER_DISPATCH,
                    OutboxEvent.created_at <= cutoff,
                )
                .order_by(OutboxEvent.created_at)
                .limit(limit)
            )
        ).scalars().all()
        pending = [(e.id, dict(e.payload or {})) for e in events]

    relayed = closed = failed = 0
    for event_id, payload in pending:
        job_id = uuid.UUID(str(payload["render_job_id"]))
        async with database.async_session_maker() as db:
            job = await db.get(RenderJob, job_id)
            status = job.status if job else None
        if status != RenderJobStatus.QUEUED:
            await _mark(job_id, "dispatched")
            closed += 1
            continue
        timeline_id = uuid.UUID(str(payload["timeline_id"]))
        preset_raw = payload.get("preset_id")
        preset_id = uuid.UUID(str(preset_raw)) if preset_raw else None
        try:
            if payload.get("kind") == "preview":
                from app.services.preview_service import get_preview_service

                svc = get_preview_service()
                await dispatch_preview_render(
                    timeline_id,
                    job_id,
                    fallback_factory=lambda: svc.execute_preview_render(job_id),
                )
            else:
                from app.services.export_service import get_export_service

                svc = get_export_service()
                await dispatch_export_render(
                    timeline_id,
                    job_id,
                    preset_id,
                    fallback_factory=lambda: svc.execute_export_render(job_id),
                )
            relayed += 1
        except RenderDispatchError:
            # dispatch already marked the job FAILED + event failed.
            failed += 1
        async with database.async_session_maker() as db:
            await db.execute(
                update(OutboxEvent)
                .where(OutboxEvent.id == event_id)
                .values(attempts=OutboxEvent.attempts + 1)
            )
            await db.commit()
    return {"relayed": relayed, "closed": closed, "failed": failed}
