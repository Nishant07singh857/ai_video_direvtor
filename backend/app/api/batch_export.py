"""Batch export API: async job, not an in-request ffmpeg fan-out.

POST /start validates + creates a durable ``BatchExportJob`` row and
returns 202 with a job id; execution runs on the Celery render queue
when enabled, else a bounded in-process background task (dev fallback,
same contract as render dispatch).  GET /jobs/{id} polls status/results.
"""

import asyncio
import logging
import re
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.media import MediaAsset
from app.models.project import Project
from app.models.reliability import BatchExportJob
from app.models.user import User
from app.services.batch_export_service import PRESET_ARGS, run_batch_export_job
from app.services.media_resolver import resolve_media_path

router = APIRouter()
logger = logging.getLogger(__name__)

AVAILABLE_PRESETS = list(PRESET_ARGS.keys())

# Bounded in-process fallback (Celery disabled): never spawn unbounded
# background ffmpeg batches from the API process.
_FALLBACK_MAX_PENDING = 20
_fallback_tasks: set[asyncio.Task] = set()


class BatchExportRequest(BaseModel):
    input_path: Optional[str] = None
    media_id: Optional[str] = None
    project_id: Optional[str] = None
    # Accepted for backward compatibility but IGNORED: honoring a
    # client-supplied output_dir is an arbitrary-file-write primitive
    # (ffmpeg -y overwrites). Output is always server-generated under
    # MEDIA_STORAGE_ROOT and returned in the response.
    output_dir: Optional[str] = None
    # Bounded fan-out per request (ffmpeg concurrency is capped in the service).
    presets: List[str] = Field(default_factory=lambda: ["youtube_1080p", "instagram_reels"], max_length=10)
    base_name: str = "export"


@router.get("/presets")
async def list_presets(current_user: User = Depends(get_current_user)):
    return {"presets": AVAILABLE_PRESETS}


def _job_payload(job: BatchExportJob) -> dict:
    from app.services.utility_download import signed_download_url
    results = []
    for r in (job.results or []):
        row = dict(r)
        if row.get("success"):
            url = signed_download_url(row.get("output_path"))
            if url:
                row["download_url"] = url
        results.append(row)
    success_count = sum(1 for r in results if r.get("success"))
    return {
        "job_id": str(job.id),
        "status": job.status,
        "output_dir": job.output_dir,
        "total": len(results) if job.status == "completed" else len(job.presets or []),
        "succeeded": success_count,
        "failed": (len(results) - success_count) if job.status == "completed" else 0,
        "results": results,
        "error": job.error,
    }


@router.post("/start", status_code=status.HTTP_202_ACCEPTED)
async def start_batch_export(
    body: BatchExportRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    media_id = body.media_id
    if not media_id and not body.input_path and body.project_id:
        try:
            proj_uuid = uuid.UUID(str(body.project_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid project_id UUID") from exc
        stmt = (
            select(MediaAsset)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(Project.id == proj_uuid, Project.user_id == current_user.id)
            .order_by(MediaAsset.created_at.desc())
        )
        asset = (await db.execute(stmt)).scalars().first()
        if not asset:
            raise HTTPException(status_code=404, detail="No media assets found in project for batch export")
        media_id = str(asset.id)

    resolved_input = await resolve_media_path(
        db=db, current_user=current_user, media_id=media_id, file_path=body.input_path
    )

    invalid = [p for p in body.presets if p not in AVAILABLE_PRESETS]
    if invalid:
        raise HTTPException(status_code=400, detail=f"Unknown presets: {invalid}. Valid: {AVAILABLE_PRESETS}")

    output_dir = str(Path(settings.MEDIA_STORAGE_ROOT) / "batch_exports" / uuid.uuid4().hex)
    # base_name becomes a filename component in the service; strip any
    # directory/traversal content so it cannot escape output_dir.
    safe_base_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(body.base_name).name).strip(".") or "export"

    job = BatchExportJob(
        user_id=current_user.id,
        status="queued",
        input_path=resolved_input,
        output_dir=output_dir,
        presets=list(body.presets),
        base_name=safe_base_name[:64],
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    dispatch = await _dispatch_batch_job(db, job.id)
    payload = _job_payload(job)
    payload["dispatch"] = dispatch
    return payload


async def _dispatch_batch_job(db: AsyncSession, job_id: uuid.UUID) -> str:
    """Celery render queue when enabled; bounded in-process fallback."""
    if settings.CELERY_ENABLED:
        try:
            from app.workers.render_tasks import batch_export_job

            await asyncio.to_thread(
                lambda: batch_export_job.apply_async(args=[str(job_id)], retry=False)
            )
            return "queued"
        except Exception as exc:
            if not settings.RENDER_SYNC_FALLBACK:
                await _fail_job(db, job_id, "Batch export queue unavailable")
                raise HTTPException(
                    status_code=503,
                    detail="Batch export queue unavailable",
                    headers={"Retry-After": "30"},
                ) from exc
            logger.warning("Batch dispatch failed (%s); in-process fallback", exc)
    if len(_fallback_tasks) >= _FALLBACK_MAX_PENDING:
        await _fail_job(db, job_id, "Batch export queue is full")
        raise HTTPException(
            status_code=503,
            detail="Batch export queue is full, please retry later",
            headers={"Retry-After": "30"},
        )
    task = asyncio.create_task(run_batch_export_job(job_id))
    _fallback_tasks.add(task)

    def _done(done: asyncio.Task) -> None:
        _fallback_tasks.discard(done)
        if not done.cancelled() and done.exception() is not None:
            logger.error("Batch export job %s failed: %s", job_id, done.exception())

    task.add_done_callback(_done)
    return "sync_fallback"


async def _fail_job(db: AsyncSession, job_id: uuid.UUID, error: str) -> None:
    await db.execute(
        update(BatchExportJob)
        .where(BatchExportJob.id == job_id)
        .values(status="failed", error=error)
    )
    await db.commit()


@router.get("/jobs/{job_id}")
async def get_batch_export_job(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    job = (
        await db.execute(
            select(BatchExportJob).where(
                BatchExportJob.id == job_id,
                BatchExportJob.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=404, detail="Batch export job not found")
    return _job_payload(job)
