"""
Rendering API endpoints.
Handles preview/export job creation, status, download, and management.
"""

import logging
import os
import asyncio
import functools
import json
import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import UUID
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, status, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import db_error_http_exception, get_db
from app.core.dependencies import get_current_user
from app.core.idempotency import (
    claim_or_replay,
    complete_claim,
    normalize_key,
    release_claim,
    request_fingerprint,
)
from app.core.queue_lock import QueueAdmissionTimeout, render_queue_lock
from app.services.render_job_service import get_render_job_service
from app.services.preview_service import get_preview_service
from app.services.export_service import get_export_service
from app.services.storage import get_storage_service
from app.models import User, RenderPreset, RenderJob, Project, RenderJobType, Timeline, RenderJobStatus
from app.models.rendering import RenderCache
from app.workers.dispatch import (
    RenderDispatchError,
    dispatch_export_render,
    dispatch_preview_render,
)
router = APIRouter()

logger = logging.getLogger(__name__)


# Queue backpressure (load report: 30/30 export jobs accepted, no signal).
# Admission is atomic: _queue_admission holds the Redis admission lock
# (app.core.queue_lock; in-process fallback) across cap-check + job
# creation, so concurrent requests cannot all slip under the cap.
# Values come from Settings (RENDER_MAX_*); module constants stay
# monkeypatchable for the load-hardening tests. The bounded dev
# sync-fallback execution caps (RENDER_SYNC_FALLBACK_*) live in
# app.workers.dispatch, which owns fallback task tracking.
_MAX_QUEUED_PER_USER = settings.RENDER_MAX_QUEUED_PER_USER
_MAX_QUEUE_DEPTH = settings.RENDER_MAX_QUEUE_DEPTH
_ACTIVE_STATUSES = (RenderJobStatus.QUEUED, RenderJobStatus.RUNNING)


async def _enforce_render_queue_caps(db: AsyncSession, user_id: UUID) -> None:
    try:
        user_active = (
            await db.execute(
                select(func.count(RenderJob.id))
                .join(Project, Project.id == RenderJob.project_id)
                .where(
                    Project.user_id == user_id,
                    RenderJob.status.in_(_ACTIVE_STATUSES),
                )
            )
        ).scalar_one()
        if user_active >= _MAX_QUEUED_PER_USER:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many queued render jobs; wait for one to finish",
                headers={"Retry-After": "30"},
            )
        total_active = (
            await db.execute(
                select(func.count(RenderJob.id)).where(
                    RenderJob.status.in_(_ACTIVE_STATUSES)
                )
            )
        ).scalar_one()
    except HTTPException:
        raise
    except Exception as exc:
        await db.rollback()
        raise db_error_http_exception(exc, "render queue check") from exc
    if total_active >= _MAX_QUEUE_DEPTH:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Render queue is full, please retry later",
            headers={"Retry-After": "30"},
        )


@asynccontextmanager
async def _queue_admission(db: AsyncSession, user_id: UUID):
    """Hold the admission lock across cap-check + job creation.

    Usage: ``async with _queue_admission(db, user.id): result = create...``
    Dispatch happens after the block (the QUEUED row already counts).
    """
    try:
        async with render_queue_lock():
            await _enforce_render_queue_caps(db, user_id)
            yield
    except QueueAdmissionTimeout as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Render queue admission busy, please retry shortly",
            headers={"Retry-After": "5"},
        ) from exc


def _dispatch_unavailable(exc: RenderDispatchError) -> HTTPException:
    """Broker/fallback dispatch failed; dispatch.py already marked the job
    FAILED, so surface 503 with the real state instead of orphaning it."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Render queue unavailable",
        headers={"Retry-After": "30"},
    )


async def get_project(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Project:
    """Get project and verify ownership."""
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.user_id == current_user.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return project


async def get_timeline(
    timeline_id: UUID,
    project: Project = Depends(get_project),
    db: AsyncSession = Depends(get_db),
) -> Timeline:
    """Get timeline and verify it belongs to the project."""
    result = await db.execute(
        select(Timeline).where(
            Timeline.id == timeline_id,
            Timeline.project_id == project.id,
        )
    )
    timeline = result.scalar_one_or_none()
    if not timeline:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Timeline not found",
        )
    return timeline


async def get_render_job(
    render_job_id: UUID,
    project: Project = Depends(get_project),
    db: AsyncSession = Depends(get_db),
) -> RenderJob:
    """Get render job and verify it belongs to the project."""
    result = await db.execute(
        select(RenderJob).where(
            RenderJob.id == render_job_id,
            RenderJob.project_id == project.id,
        )
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Render job not found",
        )
    return job


# Preview Render Endpoint
@router.post(
    "/projects/{project_id}/timelines/{timeline_id}/preview",
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_preview_render(
    project_id: UUID,
    timeline_id: UUID,
    project: Project = Depends(get_project),
    timeline: Timeline = Depends(get_timeline),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """Start a preview render for a timeline."""
    key = normalize_key(idempotency_key)
    endpoint = "render.preview"
    replay = await claim_or_replay(
        db,
        user_id=current_user.id,
        endpoint=endpoint,
        key=key,
        fingerprint=request_fingerprint(
            {"project_id": str(project_id), "timeline_id": str(timeline_id)}
        ),
    )
    if replay is not None:
        return replay
    try:
        preview_service = get_preview_service()
        async with _queue_admission(db, current_user.id):
            result = await preview_service.create_preview_job(
                project_id=project_id,
                timeline_id=timeline_id,
                user_id=current_user.id,
            )
        if not result.success:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result.error,
            )
        # Dispatch via app.workers.dispatch: broker failure with no dev sync
        # fallback marks the committed job FAILED (never orphaned QUEUED) and
        # raises RenderDispatchError -> 503 here.
        try:
            dispatch_status = await dispatch_preview_render(
                timeline_id,
                result.render_job.id,
                fallback_factory=lambda: preview_service.execute_preview_render(
                    result.render_job.id
                ),
            )
        except RenderDispatchError as exc:
            raise _dispatch_unavailable(exc) from exc
        response = {
            "render_job_id": str(result.render_job.id),
            "status": "queued",
            "dispatch": dispatch_status,
        }
    except Exception:
        await release_claim(db, user_id=current_user.id, endpoint=endpoint, key=key)
        raise
    await complete_claim(
        db, user_id=current_user.id, endpoint=endpoint, key=key,
        response_status=202, response=response,
    )
    return response


async def _dispatch_export_render(
    export_service, timeline_id: UUID, render_job_id: UUID, preset_id: Optional[UUID]
) -> str:
    """Dispatch export via app.workers.dispatch (broker, or bounded dev
    sync fallback); dispatch failure marks the job FAILED and becomes 503."""
    try:
        return await dispatch_export_render(
            timeline_id,
            render_job_id,
            preset_id,
            fallback_factory=lambda: export_service.execute_export_render(render_job_id),
        )
    except RenderDispatchError as exc:
        raise _dispatch_unavailable(exc) from exc


# Export Render Endpoint
@router.post(
    "/projects/{project_id}/timelines/{timeline_id}/export",
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_export_render(
    project_id: UUID,
    timeline_id: UUID,
    preset_id: Optional[UUID] = Query(None),
    body: Optional[Dict[str, Any]] = Body(None),
    project: Project = Depends(get_project),
    timeline: Timeline = Depends(get_timeline),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """Start an export render for a timeline."""
    if body and body.get("preset_id"):
        try:
            preset_id = UUID(str(body["preset_id"]))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Invalid preset_id") from exc
    key = normalize_key(idempotency_key)
    endpoint = "render.export"
    replay = await claim_or_replay(
        db,
        user_id=current_user.id,
        endpoint=endpoint,
        key=key,
        fingerprint=request_fingerprint(
            {
                "project_id": str(project_id),
                "timeline_id": str(timeline_id),
                "preset_id": str(preset_id) if preset_id else None,
            }
        ),
    )
    if replay is not None:
        return replay
    try:
        export_service = get_export_service()
        async with _queue_admission(db, current_user.id):
            result = await export_service.create_export_job(
                project_id=project_id,
                timeline_id=timeline_id,
                user_id=current_user.id,
                preset_id=preset_id,
            )
        if not result.success:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result.error,
            )
        dispatch_status = await _dispatch_export_render(
            export_service, timeline_id, result.render_job.id, result.render_job.preset_id
        )
        response = {
            "render_job_id": str(result.render_job.id),
            "status": "queued",
            "dispatch": dispatch_status,
        }
    except Exception:
        await release_claim(db, user_id=current_user.id, endpoint=endpoint, key=key)
        raise
    await complete_claim(
        db, user_id=current_user.id, endpoint=endpoint, key=key,
        response_status=202, response=response,
    )
    return response


# List Render Jobs
@router.get("/projects/{project_id}/renders")
async def list_render_jobs(
    project_id: UUID,
    job_type: Optional[RenderJobType] = None,
    status: Optional[RenderJobStatus] = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    project: Project = Depends(get_project),
):
    """List all render jobs for a project."""
    render_job_service = get_render_job_service()

    jobs = await render_job_service.list_jobs(
        project_id=project_id,
        job_type=job_type,
        status=status,
        limit=limit,
        offset=offset,
    )

    job_infos = []
    for job in jobs:
        info = await render_job_service.get_job_info(job)
        job_infos.append({
            "id": str(info.id),
            "timeline_id": str(info.timeline_id) if info.timeline_id else None,
            "job_type": info.job_type.value,
            "status": info.status.value,
            "progress": info.progress,
            "output_storage_key": info.output_storage_key,
            "output_size": info.output_size,
            "duration": info.duration,
            "width": info.width,
            "height": info.height,
            "fps": info.fps,
            "video_codec": info.video_codec,
            "bitrate": info.bitrate,
            "error_message": info.error_message,
            "created_at": info.created_at.isoformat() if info.created_at else None,
            "started_at": info.started_at.isoformat() if info.started_at else None,
            "completed_at": info.completed_at.isoformat() if info.completed_at else None,
            "preset_name": info.preset_name,
            "preset_platform": info.preset_platform,
        })

    return {
        "project_id": str(project_id),
        "renders": job_infos,
        "total": len(job_infos),
    }


# Get Render Job Detail
@router.get("/projects/{project_id}/renders/{render_job_id}")
async def get_render_job_detail(
    project_id: UUID,
    render_job_id: UUID,
    project: Project = Depends(get_project),
    render_job: RenderJob = Depends(get_render_job),
):
    """Get detailed information about a render job."""
    render_job_service = get_render_job_service()
    info = await render_job_service.get_job_info(render_job)

    return {
        "id": str(info.id),
        "project_id": str(info.project_id),
        "timeline_id": str(info.timeline_id) if info.timeline_id else None,
        "job_type": info.job_type.value,
        "status": info.status.value,
        "progress": info.progress,
        "output_storage_key": info.output_storage_key,
        "output_size": info.output_size,
        "duration": info.duration,
        "width": info.width,
        "height": info.height,
        "fps": info.fps,
        "video_codec": info.video_codec,
        "bitrate": info.bitrate,
        "error_message": info.error_message,
        "ffmpeg_cmd": render_job.ffmpeg_cmd,
        "created_at": info.created_at.isoformat() if info.created_at else None,
        "started_at": info.started_at.isoformat() if info.started_at else None,
        "completed_at": info.completed_at.isoformat() if info.completed_at else None,
        "preset_name": info.preset_name,
        "preset_platform": info.preset_platform,
    }


# Download Rendered File
@router.get("/projects/{project_id}/renders/{render_job_id}/download")
async def download_render(
    project_id: UUID,
    render_job_id: UUID,
    project: Project = Depends(get_project),
    render_job: RenderJob = Depends(get_render_job),
):
    """Download a rendered video file."""
    if render_job.status != RenderJobStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Render job not completed. Status: {render_job.status.value}",
        )

    if not render_job.output_storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Render output not found",
        )

    storage = get_storage_service()
    file_path = storage.get_path(render_job.output_storage_key)

    if not os.path.exists(file_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Render file not found on disk",
        )

    # Determine filename
    filename = f"render_{render_job.job_type.value}.mp4"
    if render_job.timeline_id:
        filename = f"timeline_{render_job.timeline_id}_{render_job.job_type.value}.mp4"

    return FileResponse(
        path=file_path,
        filename=filename,
        media_type="video/mp4",
    )


# Cancel Render Job
@router.delete("/projects/{project_id}/renders/{render_job_id}")
async def cancel_render_job(
    project_id: UUID,
    render_job_id: UUID,
    project: Project = Depends(get_project),
    render_job: RenderJob = Depends(get_render_job),
):
    """Cancel a queued or running render job."""
    render_job_service = get_render_job_service()

    if render_job.status in (RenderJobStatus.COMPLETED, RenderJobStatus.FAILED, RenderJobStatus.CANCELLED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot cancel job with status: {render_job.status.value}",
        )

    success = await render_job_service.cancel_job(render_job_id, project_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to cancel job",
        )

    return {
        "render_job_id": str(render_job_id),
        "status": "cancelled",
    }


# Retry Render Job
@router.post("/projects/{project_id}/renders/{render_job_id}/retry")
async def retry_render_job(
    project_id: UUID,
    render_job_id: UUID,
    project: Project = Depends(get_project),
    render_job: RenderJob = Depends(get_render_job),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retry a failed or cancelled render job."""
    render_job_service = get_render_job_service()

    if render_job.status not in (RenderJobStatus.FAILED, RenderJobStatus.CANCELLED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Can only retry failed or cancelled jobs. Current status: {render_job.status.value}",
        )

    async with _queue_admission(db, current_user.id):
        new_job = await render_job_service.retry_job(render_job_id, project_id)

    if not new_job:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to create retry job",
        )

    # Dispatch the new job; a preset-less export still dispatches (worker
    # parses "" back to None) instead of the old silent no-op orphan.
    if new_job.timeline_id is None:
        await render_job_service.update_job_status(
            new_job.id,
            RenderJobStatus.FAILED,
            error_message="Render job has no timeline; cannot retry",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Render queue unavailable",
            headers={"Retry-After": "30"},
        )
    try:
        if new_job.job_type == RenderJobType.PREVIEW:
            preview_service = get_preview_service()
            dispatch_status = await dispatch_preview_render(
                new_job.timeline_id,
                new_job.id,
                fallback_factory=lambda: preview_service.execute_preview_render(new_job.id),
            )
        else:
            export_service = get_export_service()
            dispatch_status = await dispatch_export_render(
                new_job.timeline_id,
                new_job.id,
                new_job.preset_id,
                fallback_factory=lambda: export_service.execute_export_render(new_job.id),
            )
    except RenderDispatchError as exc:
        raise _dispatch_unavailable(exc) from exc

    return {
        "render_job_id": str(new_job.id),
        "status": "queued",
        "dispatch": dispatch_status,
    }


# Delete Render Job
@router.delete("/projects/{project_id}/renders/{render_job_id}/delete")
async def delete_render_job(
    project_id: UUID,
    render_job_id: UUID,
    project: Project = Depends(get_project),
    render_job: RenderJob = Depends(get_render_job),
):
    """Delete a render job and its output file."""
    render_job_service = get_render_job_service()

    success = await render_job_service.delete_job(render_job_id, project_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to delete job",
        )

    return {
        "render_job_id": str(render_job_id),
        "status": "deleted",
    }


# List Render Presets
@router.get("/render-presets")
async def list_render_presets(
    current_user: User = Depends(get_current_user),
):
    """List all available render presets."""
    render_job_service = get_render_job_service()

    presets = await render_job_service.list_presets()

    return {
        "presets": [
            {
                "id": str(p.id),
                "name": p.name,
                "platform": p.platform.value,
                "width": p.width,
                "height": p.height,
                "fps": p.fps,
                "video_codec": p.video_codec,
                "video_bitrate": p.video_bitrate,
                "crf": p.crf,
                "preset": p.preset,
                "audio_codec": p.audio_codec,
                "audio_bitrate": p.audio_bitrate,
                "pixel_format": p.pixel_format,
                "container": p.container,
                "is_default": p.is_default,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in presets
        ]
    }


# Get Render Preset
@router.get("/render-presets/{preset_id}")
async def get_render_preset(
    preset_id: UUID,
    current_user: User = Depends(get_current_user),
):
    """Get a specific render preset."""
    render_job_service = get_render_job_service()

    preset = await render_job_service.get_preset(preset_id)

    if not preset:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Preset not found",
        )

    return {
        "id": str(preset.id),
        "name": preset.name,
        "platform": preset.platform.value,
        "width": preset.width,
        "height": preset.height,
        "fps": preset.fps,
        "video_codec": preset.video_codec,
        "video_bitrate": preset.video_bitrate,
        "crf": preset.crf,
        "preset": preset.preset,
        "audio_codec": preset.audio_codec,
        "audio_bitrate": preset.audio_bitrate,
        "pixel_format": preset.pixel_format,
        "container": preset.container,
        "is_default": preset.is_default,
        "created_at": preset.created_at.isoformat() if preset.created_at else None,
    }


# ---------------------------------------------------------------------------
# Phase 32B — Real-time render progress
# ---------------------------------------------------------------------------

import re
import math
from datetime import datetime, timezone as _tz


@router.get("/jobs/{job_id}/progress", summary="Real-time FFmpeg render progress")
async def get_render_job_progress(
    job_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Return real-time progress for any render job.

    Response:
    - progress            – 0.0-1.0 fractional progress
    - progress_pct        – 0-100 integer percentage
    - status              – job status string
    - current_frame       – estimated frames rendered
    - fps                 – output fps
    - estimated_remaining – seconds remaining (None when not running)
    - error_message       – populated when status is failed
    """
    result = await db.execute(select(RenderJob).where(RenderJob.id == job_id))
    job: Optional[RenderJob] = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Render job not found")

    # Authorise: job must belong to a project owned by current_user
    proj_result = await db.execute(
        select(Project).where(Project.id == job.project_id)
    )
    project = proj_result.scalar_one_or_none()
    if not project or project.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Render job not found")

    progress_frac: float = max(0.0, min(1.0, job.progress / 100.0))

    # Parse fps from stored ffmpeg command string (e.g. "-r 30")
    cmd_fps: Optional[int] = None
    if job.ffmpeg_cmd:
        m = re.search(r"-r\s+(\d+)", job.ffmpeg_cmd)
        if m:
            try:
                cmd_fps = int(m.group(1))
            except ValueError:
                pass

    effective_fps: int = job.fps or cmd_fps or 30

    # Estimate current frame
    total_frames: Optional[int] = None
    if job.duration and job.duration > 0:
        total_frames = int(math.ceil(job.duration * effective_fps))
    current_frame: Optional[int] = int(total_frames * progress_frac) if total_frames else None

    # Estimate remaining seconds for running jobs
    estimated_remaining: Optional[float] = None
    now = datetime.now(_tz.utc)
    if job.status == RenderJobStatus.RUNNING and job.started_at and progress_frac > 0.01:
        started = job.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=_tz.utc)
        elapsed = (now - started).total_seconds()
        if progress_frac < 1.0:
            estimated_remaining = round(elapsed / progress_frac * (1.0 - progress_frac), 1)

    return {
        "job_id": str(job.id),
        "status": job.status.value,
        "progress": round(progress_frac, 4),
        "progress_pct": job.progress,
        "current_frame": current_frame,
        "fps": effective_fps,
        "estimated_remaining": estimated_remaining,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "error_message": job.error_message,
    }


class CreateJobRequest(BaseModel):
    timeline_id: str
    preset_name: str


@router.post("/jobs", status_code=status.HTTP_201_CREATED)
async def create_rendering_job(
    body: CreateJobRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        t_uuid = UUID(body.timeline_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid timeline_id format")

    timeline_res = await db.execute(
        select(Timeline)
        .join(Project, Project.id == Timeline.project_id)
        .where(Timeline.id == t_uuid, Project.user_id == current_user.id)
    )
    timeline = timeline_res.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    escaped_name = (
        body.preset_name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    preset_res = await db.execute(
        select(RenderPreset).where(RenderPreset.name.ilike(f"%{escaped_name}%", escape="\\"))
    )
    preset = preset_res.scalars().first()
    preset_id = preset.id if preset else None

    export_service = get_export_service()
    async with _queue_admission(db, current_user.id):
        result = await export_service.create_export_job(
            project_id=timeline.project_id,
            timeline_id=timeline.id,
            user_id=current_user.id,
            preset_id=preset_id,
        )
    if not result.success:
        raise HTTPException(status_code=400, detail=result.error)

    dispatch_status = await _dispatch_export_render(
        export_service,
        timeline.id,
        result.render_job.id,
        result.render_job.preset_id,
    )

    job_id = str(result.render_job.id)
    return {
        "job_id": job_id,
        "render_job_id": job_id,
        "status": "queued",
        "dispatch": dispatch_status,
        "preset_name": body.preset_name,
    }


@router.post("/jobs/{job_id}/cancel")
async def cancel_job_endpoint(
    job_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(RenderJob)
        .join(Project, Project.id == RenderJob.project_id)
        .where(RenderJob.id == job_id, Project.user_id == current_user.id)
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Render job not found")

    render_job_service = get_render_job_service()
    await render_job_service.cancel_job(job_id, job.project_id)
    return {"status": "cancelled", "job_id": str(job_id)}


def _test_hw_encoder_usable(ffmpeg_bin: str, encoder: str) -> bool:
    """Verify runtime hardware device initialization via a 1-frame null mux test."""
    try:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-y",
                "-f", "lavfi",
                "-i", "color=c=black:s=64x64:d=0.04",
                "-frames:v", "1",
                "-c:v", encoder,
                "-f", "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        return proc.returncode == 0
    except Exception:
        return False


@functools.lru_cache(maxsize=1)
def _probe_ffmpeg_encoders() -> Dict[str, Any]:
    ffmpeg_bin = shutil.which(settings.FFMPEG_PATH or "ffmpeg")
    if not ffmpeg_bin:
        empty = {"nvenc": False, "qsv": False, "amf": False, "videotoolbox": False}
        return {
            "ffmpeg_available": False,
            "compiled_encoders": dict(empty),
            "hardware_encoders": dict(empty),
            "recommended_hwaccel": None,
            "fallback_encoder": "libx264",
        }
    try:
        proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        out = proc.stdout or ""
    except Exception:
        out = ""

    codec_map = {
        "nvenc": "h264_nvenc",
        "qsv": "h264_qsv",
        "amf": "h264_amf",
        "videotoolbox": "h264_videotoolbox",
    }
    compiled = {k: (codec in out) for k, codec in codec_map.items()}
    usable = {
        k: (compiled[k] and _test_hw_encoder_usable(ffmpeg_bin, codec))
        for k, codec in codec_map.items()
    }
    recommended = next((k for k, v in usable.items() if v), None)
    return {
        "ffmpeg_available": True,
        "compiled_encoders": compiled,
        "hardware_encoders": usable,
        "recommended_hwaccel": recommended,
        "fallback_encoder": "libx264",
    }


@router.get("/capabilities")
async def get_render_capabilities(current_user: User = Depends(get_current_user)):
    """Detect available FFmpeg software & GPU encoders (NVENC/QSV/AMF/VideoToolbox)."""
    # First call runs subprocess probes; keep them off the event loop.
    return await asyncio.to_thread(_probe_ffmpeg_encoders)


@router.get("/projects/{project_id}/cache")
async def list_render_cache(
    project_id: UUID,
    project: Project = Depends(get_project),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(RenderCache).where(RenderCache.project_id == project.id)
        )
    ).scalars().all()
    return {
        "project_id": str(project.id),
        "entries": [
            {
                "id": str(r.id),
                "timeline_id": str(r.timeline_id) if r.timeline_id else None,
                "cache_key": r.cache_key,
                "size_bytes": r.size_bytes,
                "is_valid": r.is_valid,
            }
            for r in rows
        ],
    }


@router.delete("/projects/{project_id}/timelines/{timeline_id}/cache")
async def invalidate_render_cache(
    project_id: UUID,
    timeline_id: UUID,
    timeline: Timeline = Depends(get_timeline),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        delete(RenderCache).where(
            RenderCache.project_id == timeline.project_id,
            RenderCache.timeline_id == timeline.id,
        )
    )
    await db.commit()
    return {"status": "invalidated", "removed_entries": res.rowcount or 0}


@router.get("/jobs/{job_id}/progress-stream")
async def stream_render_job_progress(
    job_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    owned_check = await db.execute(
        select(RenderJob)
        .join(Project, Project.id == RenderJob.project_id)
        .where(RenderJob.id == job_id, Project.user_id == current_user.id)
    )
    if owned_check.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Render job not found")

    async def event_generator():
        while True:
            if await request.is_disconnected():
                break
            result = await db.execute(
                select(RenderJob)
                .join(Project, Project.id == RenderJob.project_id)
                .where(RenderJob.id == job_id, Project.user_id == current_user.id)
            )
            job = result.scalar_one_or_none()
            if not job:
                yield f"data: {json.dumps({'error': 'Job not found', 'status': 'failed'})}\n\n"
                break

            progress_frac = max(0.0, min(1.0, (job.progress or 0) / 100.0))
            fps_val = float(getattr(job, "fps", None) or 30.0)
            duration_val = float(getattr(job, "duration", None) or 0.0)
            total_frames = max(0, int(round(duration_val * fps_val)))
            current_frame = int(round(total_frames * progress_frac)) if total_frames > 0 else 0

            estimated_remaining: Optional[int] = None
            if job.status == RenderJobStatus.RUNNING and progress_frac > 0.0 and getattr(job, "started_at", None):
                started_at = job.started_at
                if started_at.tzinfo is None:
                    elapsed = max(0.0, (datetime.utcnow() - started_at).total_seconds())
                else:
                    elapsed = max(0.0, (datetime.now(timezone.utc) - started_at).total_seconds())
                estimated_remaining = max(0, int(round((elapsed / progress_frac) * (1.0 - progress_frac))))

            payload = {
                "job_id": str(job.id),
                "status": job.status.value,
                "progress": round(progress_frac, 4),
                "progress_pct": job.progress,
                "current_frame": current_frame,
                "total_frames": total_frames,
                "estimated_remaining": estimated_remaining,
                "output_url": f"/api/v1/rendering/projects/{job.project_id}/renders/{job.id}/download" if job.status == RenderJobStatus.COMPLETED else None,
                "error_message": job.error_message,
            }
            yield f"data: {json.dumps(payload)}\n\n"
            if job.status in (RenderJobStatus.COMPLETED, RenderJobStatus.FAILED, RenderJobStatus.CANCELLED):
                break
            await asyncio.sleep(1.0)

    return StreamingResponse(event_generator(), media_type="text/event-stream")

