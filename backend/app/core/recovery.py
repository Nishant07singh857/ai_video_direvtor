"""Failure Recovery Manager (Phase 44): Stale job sweep, temp file cleanup, async retries."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.analysis import AnalysisJob, AnalysisStatus
from app.models.rendering import RenderJob, RenderJobStatus

logger = logging.getLogger(__name__)
T = TypeVar("T")


class FailureRecoveryManager:
    """Recovers stalled jobs, cleans orphan temp uploads, and provides backoff retry."""

    def __init__(self, stale_minutes: int = 30) -> None:
        self.stale_minutes = stale_minutes

    async def recover_stalled_jobs(
        self, db: AsyncSession, stale_minutes: int | None = None
    ) -> Dict[str, int]:
        """Mark RenderJobs/AnalysisJobs stuck RUNNING past cutoff as FAILED."""
        cutoff = datetime.now(UTC) - timedelta(
            minutes=stale_minutes if stale_minutes is not None else self.stale_minutes
        )

        stalled_renders = (
            await db.execute(
                select(RenderJob).where(
                    RenderJob.status == RenderJobStatus.RUNNING,
                    RenderJob.updated_at < cutoff,
                )
            )
        ).scalars().all()
        for job in stalled_renders:
            job.status = RenderJobStatus.FAILED
            job.error_message = "Recovered by FailureRecoveryManager: job exceeded active timeout"

        stalled_analysis = (
            await db.execute(
                select(AnalysisJob).where(
                    AnalysisJob.status == AnalysisStatus.RUNNING,
                    AnalysisJob.updated_at < cutoff,
                )
            )
        ).scalars().all()
        for job in stalled_analysis:
            job.status = AnalysisStatus.FAILED
            job.error_message = "Recovered by FailureRecoveryManager: analysis timed out"

        await db.commit()
        return {
            "recovered_render_jobs": len(stalled_renders),
            "recovered_analysis_jobs": len(stalled_analysis),
        }

    def cleanup_orphaned_temp_files(
        self, root: str | None = None, older_than_hours: int = 12
    ) -> Dict[str, Any]:
        """Remove unfinished '.uploading' temp files older than threshold."""
        base = Path(root or settings.MEDIA_STORAGE_ROOT).resolve()
        if not base.exists():
            return {"removed_files": 0, "freed_bytes": 0}

        cutoff_ts = (datetime.now(UTC) - timedelta(hours=older_than_hours)).timestamp()
        removed = 0
        freed = 0
        for item in base.rglob("*.uploading"):
            try:
                stat = item.stat()
                if stat.st_mtime < cutoff_ts:
                    size = stat.st_size
                    item.unlink(missing_ok=True)
                    removed += 1
                    freed += size
            except OSError as exc:
                logger.warning("Could not remove temp file %s: %s", item, exc)
        return {"removed_files": removed, "freed_bytes": freed}

    @staticmethod
    async def retry_async(
        fn: Callable[[], Awaitable[T]],
        retries: int = 3,
        base_delay: float = 0.5,
    ) -> T:
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                return await fn()
            except Exception as exc:
                last_exc = exc
                if attempt < retries:
                    await asyncio.sleep(base_delay * (2 ** attempt))
        assert last_exc is not None
        raise last_exc
