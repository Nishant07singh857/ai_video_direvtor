"""Periodic maintenance tasks (beat-scheduled, maintenance queue).

Autosave runs here — one scheduler, one maintenance worker — instead of in
every API process. The in-process loop in ``main.py`` is still lock-guarded
by the same Redis lock in AutosaveService, so the two can never snapshot
concurrently while both exist.
"""

import asyncio

from celery import shared_task

from app.workers import DeadLetterTask


@shared_task(
    base=DeadLetterTask, name="app.workers.maintenance_tasks.autosave_timelines"
)
def autosave_timelines() -> dict:
    """Snapshot recently-changed timelines (bounded, lock-guarded)."""
    return asyncio.run(_autosave_timelines_async())


async def _autosave_timelines_async() -> dict:
    from app.services.autosave_service import AutosaveService

    saved = await AutosaveService(interval_seconds=300).run_once()
    return {"snapshots_saved": saved}


@shared_task(
    base=DeadLetterTask, name="app.workers.maintenance_tasks.relay_outbox"
)
def relay_outbox() -> dict:
    """Re-dispatch render jobs whose outbox event never got dispatched."""
    return asyncio.run(_relay_outbox_async())


async def _relay_outbox_async() -> dict:
    from app.core.outbox import relay_pending_outbox

    return await relay_pending_outbox()
