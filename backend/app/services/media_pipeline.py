"""Bounded, deduplicated, restart-recoverable media processing pipeline.

Single entry point for post-upload work (metadata/analysis + proxy/thumbnail),
used by the upload API, the chunked-upload completion, the retry endpoint and
startup recovery. Before this module the work was spawned ad-hoc from the
upload request (FastAPI BackgroundTasks + create_task), so a server restart
left media stuck in UPLOADED/PROCESSING forever with no way to resume short
of delete + re-upload (drive-video test, 2026-12-23: 15 files stuck).

Guarantees:
- Bounded concurrency: analysis and proxy encoding are semaphore-capped
  (settings.MEDIA_ANALYSIS_CONCURRENCY / MEDIA_PROXY_CONCURRENCY); queued
  work is never silently dropped (the old proxy path dropped jobs once 50
  were pending, leaving media without proxies).
- Idempotent enqueue: a media id already queued/running is not queued again,
  so startup recovery + a manual retry + a duplicate complete() cannot run
  the same analysis twice concurrently. Re-running analysis itself is
  idempotent (handlers replace prior rows; see media_analysis).
- Restart recovery: recover_stuck_media() requeues UPLOADED/PROCESSING media
  whose source file is still on disk and marks file-missing media FAILED
  with an actionable message instead of leaving it stuck.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import uuid
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select

from app.core import database
from app.core.config import settings
from app.models import MediaAsset, MediaStatus, MediaType
from app.services.storage import get_storage_service

logger = logging.getLogger(__name__)

# Module-level semaphores (same pattern the upload API used before).
# Tests may monkeypatch these to change the bound.
ANALYSIS_SEMAPHORE = asyncio.Semaphore(settings.MEDIA_ANALYSIS_CONCURRENCY)
PROXY_SEMAPHORE = asyncio.Semaphore(settings.MEDIA_PROXY_CONCURRENCY)
# Thumbnails are a single seek+frame grab; they should not queue behind
# full proxy encodes, so they get their own (cheap) bound.
THUMBNAIL_SEMAPHORE = asyncio.Semaphore(4)

_inflight: dict[uuid.UUID, asyncio.Task] = {}
_derivative_inflight: dict[tuple[uuid.UUID, str], asyncio.Task] = {}


def _forget_derivative(key: tuple[uuid.UUID, str], _task: asyncio.Task) -> None:
    _derivative_inflight.pop(key, None)


def _forget_inflight(media_id: uuid.UUID, _task: asyncio.Task) -> None:
    _inflight.pop(media_id, None)


def is_inflight(media_id: uuid.UUID) -> bool:
    task = _inflight.get(media_id)
    return task is not None and not task.done()


def pending_counts() -> dict[str, int]:
    return {
        "processing_inflight": sum(1 for t in _inflight.values() if not t.done()),
        "derivatives_inflight": sum(
            1 for t in _derivative_inflight.values() if not t.done()
        ),
    }


async def wait_for_idle(timeout: float = 120.0) -> None:
    """Wait until all queued processing/derivative work finishes (tests/ops)."""
    async def _drain() -> None:
        while True:
            tasks = [t for t in _inflight.values() if not t.done()]
            tasks += [t for t in _derivative_inflight.values() if not t.done()]
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    await asyncio.wait_for(_drain(), timeout=timeout)


def _source_path(media: MediaAsset) -> str:
    return get_storage_service().get_path(media.storage_key)


def _proxy_path(project_id: uuid.UUID, media_id: uuid.UUID) -> Path:
    return (
        Path(settings.MEDIA_STORAGE_ROOT)
        / "projects" / str(project_id) / "proxy" / f"{media_id}_proxy.mp4"
    )


def _thumbnail_path(project_id: uuid.UUID, media_id: uuid.UUID) -> Path:
    return (
        Path(settings.MEDIA_STORAGE_ROOT)
        / "projects" / str(project_id) / "thumbnails" / f"{media_id}.jpg"
    )


def derivative_readiness(media: MediaAsset) -> dict[str, bool]:
    def _ready(path: Path) -> bool:
        try:
            return path.is_file() and path.stat().st_size > 0
        except OSError:
            return False

    return {
        "proxy_ready": _ready(_proxy_path(media.project_id, media.id)),
        "thumbnail_ready": _ready(_thumbnail_path(media.project_id, media.id)),
    }


def enqueue_derivatives(media: MediaAsset) -> list[str]:
    """Queue missing proxy/thumbnail generation; skip ones already on disk.

    Returns the derivative kinds actually queued (empty when both exist or
    already in flight) -- the fast path that makes recovery/retry cheap.
    """
    if media.media_type != MediaType.VIDEO:
        return []
    readiness = derivative_readiness(media)
    queued: list[str] = []
    source = _source_path(media)

    if not readiness["thumbnail_ready"]:
        key = (media.id, "thumbnail")
        if key not in _derivative_inflight or _derivative_inflight[key].done():
            async def _thumb() -> None:
                from app.services.media_processing import generate_thumbnail

                async with THUMBNAIL_SEMAPHORE:
                    try:
                        await generate_thumbnail(
                            source, time_offset=1.0,
                            media_id=str(media.id), project_id=str(media.project_id),
                        )
                    except Exception as exc:  # regenerable; never fail media
                        logger.warning("thumbnail failed for %s: %s", media.id, exc)

            task = asyncio.create_task(_thumb())
            _derivative_inflight[key] = task
            task.add_done_callback(functools.partial(_forget_derivative, key))
            queued.append("thumbnail")

    if not readiness["proxy_ready"]:
        key = (media.id, "proxy")
        if key not in _derivative_inflight or _derivative_inflight[key].done():
            async def _proxy() -> None:
                from app.services.media_processing import generate_proxy

                async with PROXY_SEMAPHORE:
                    try:
                        proxy_dir = (
                            Path(settings.MEDIA_STORAGE_ROOT)
                            / "projects" / str(media.project_id) / "proxy"
                        )
                        await generate_proxy(str(media.id), source, str(proxy_dir))
                    except Exception as exc:  # regenerable; never fail media
                        logger.warning("proxy failed for %s: %s", media.id, exc)

            task = asyncio.create_task(_proxy())
            _derivative_inflight[key] = task
            task.add_done_callback(functools.partial(_forget_derivative, key))
            queued.append("proxy")

    return queued


async def process_media_now(media_id: uuid.UUID, *, force: bool = False) -> bool:
    """Run processing for one media asset to a terminal status.

    Idempotent: READY media is a no-op unless force=True; analysis handlers
    replace prior results, so re-running after a crash mid-analysis does not
    duplicate shots/keyframes/scenes/transcripts.
    """
    async with database.async_session_maker() as session:
        media = await session.get(MediaAsset, media_id)
        if media is None:
            return False
        if media.status == MediaStatus.READY and not force:
            enqueue_derivatives(media)
            return True
        source = _source_path(media)
        if not os.path.isfile(source):
            media.status = MediaStatus.FAILED
            media.error_message = (
                "Source file missing on disk (interrupted upload or restart); "
                "re-upload required"
            )
            await session.commit()
            return False
        media.status = MediaStatus.PROCESSING
        media.error_message = None
        await session.commit()
        media_type = media.media_type
        storage_key = media.storage_key

    try:
        if media_type == MediaType.VIDEO:
            # Derivatives in parallel with analysis (bounded separately);
            # thumbnail lands in ~a second so the UI has a poster fast.
            async with database.async_session_maker() as session:
                media = await session.get(MediaAsset, media_id)
                if media is not None:
                    enqueue_derivatives(media)

            from app.services.media_analysis import get_media_analysis_service

            result = await get_media_analysis_service().analyze_media(media_id)
            failed = [
                name for name, job in result.get("jobs", {}).items()
                if not job.get("success")
            ]
            if failed:
                raise RuntimeError(
                    "Media analysis failed for: " + ", ".join(sorted(failed))
                )
        else:
            from video_engine.ingestion.processor import MediaProcessor

            metadata = await MediaProcessor().extract_metadata(
                get_storage_service().get_path(storage_key)
            )
            async with database.async_session_maker() as session:
                media = await session.get(MediaAsset, media_id)
                if media is not None:
                    # Still image ki koi duration nahi hoti; ffprobe
                    # JPG par 0.04s deta hai aur export phir har
                    # photo clip ko "exceeds source duration" bolkar
                    # rok deta tha (photo-card demo, 2027-01-01).
                    media.duration = (None if media_type == MediaType.IMAGE
                                      else metadata.duration)
                    media.width = metadata.width
                    media.height = metadata.height
                    media.fps = metadata.fps
                    media.video_codec = metadata.video_codec
                    media.audio_codec = metadata.audio_codec
                    media.bitrate = metadata.bitrate
                    media.status = MediaStatus.READY
                    media.error_message = None
                    await session.commit()
        # analyze_media already set READY/FAILED for video; make the
        # terminal state explicit for every path.
        async with database.async_session_maker() as session:
            media = await session.get(MediaAsset, media_id)
            if media is not None and media.status == MediaStatus.PROCESSING:
                media.status = MediaStatus.READY
                media.error_message = None
                await session.commit()
        return True
    except Exception as exc:
        logger.warning("media processing failed for %s: %s", media_id, exc)
        async with database.async_session_maker() as session:
            media = await session.get(MediaAsset, media_id)
            if media is not None:
                media.status = MediaStatus.FAILED
                media.error_message = str(exc)[:2000]
                await session.commit()
        return False


def enqueue_media_processing(media_id: uuid.UUID, *, force: bool = False) -> bool:
    """Queue processing under the analysis bound. False if already in flight."""
    if is_inflight(media_id):
        return False

    async def _run() -> None:
        async with ANALYSIS_SEMAPHORE:
            await process_media_now(media_id, force=force)

    task = asyncio.create_task(_run())
    _inflight[media_id] = task
    task.add_done_callback(functools.partial(_forget_inflight, media_id))
    return True


async def recover_stuck_media(
    *,
    limit: int = 500,
    regenerate_missing_derivatives: bool = True,
    derivative_limit: int = 200,
) -> dict[str, Any]:
    """Requeue media left UPLOADED/PROCESSING by a restart; idempotent.

    Media whose source file vanished is marked FAILED (actionable) rather
    than left stuck. Safe to call repeatedly and concurrently with uploads:
    enqueue dedupes anything already in flight.
    """
    stuck_statuses = (
        MediaStatus.UPLOADING,
        MediaStatus.UPLOADED,
        MediaStatus.PROCESSING,
    )
    requeued = 0
    already = 0
    failed_missing = 0
    derivatives_queued = 0

    async with database.async_session_maker() as session:
        rows = (
            await session.execute(
                select(MediaAsset)
                .where(MediaAsset.status.in_(stuck_statuses))
                .order_by(MediaAsset.created_at.asc())
                .limit(limit)
            )
        ).scalars().all()
        scanned = len(rows)
        for media in rows:
            if is_inflight(media.id):
                already += 1
                continue
            if not os.path.isfile(_source_path(media)):
                media.status = MediaStatus.FAILED
                media.error_message = (
                    "Source file missing on disk after restart; re-upload required"
                )
                failed_missing += 1
                continue
            if enqueue_media_processing(media.id, force=True):
                requeued += 1
            else:
                already += 1
        await session.commit()

        if regenerate_missing_derivatives:
            ready_videos = (
                await session.execute(
                    select(MediaAsset)
                    .where(
                        MediaAsset.status == MediaStatus.READY,
                        MediaAsset.media_type == MediaType.VIDEO,
                    )
                    .order_by(MediaAsset.created_at.asc())
                    .limit(derivative_limit)
                )
            ).scalars().all()
            for media in ready_videos:
                if os.path.isfile(_source_path(media)):
                    derivatives_queued += len(enqueue_derivatives(media))

    summary = {
        "scanned": scanned,
        "requeued": requeued,
        "already_inflight": already,
        "failed_missing_file": failed_missing,
        "derivatives_queued": derivatives_queued,
    }
    if scanned or derivatives_queued:
        logger.info("media recovery: %s", summary)
    return summary


async def processing_status(media: MediaAsset) -> dict[str, Any]:
    """Progress view for one media asset (status API + batch polling)."""
    from app.models import AnalysisJob

    async with database.async_session_maker() as session:
        jobs = (
            await session.execute(
                select(AnalysisJob)
                .where(AnalysisJob.media_asset_id == media.id)
                .order_by(AnalysisJob.created_at.asc())
            )
        ).scalars().all()

    job_views = [
        {
            "analysis_type": (
                job.analysis_type.value
                if hasattr(job.analysis_type, "value")
                else str(job.analysis_type)
            ),
            "status": job.status.value if hasattr(job.status, "value") else str(job.status),
            "progress": job.progress,
            "error_message": job.error_message,
        }
        for job in jobs
    ]
    if media.status == MediaStatus.READY:
        progress: Optional[int] = 100
    elif jobs:
        progress = int(
            sum(100 if j["status"] == "completed" else int(j["progress"] or 0)
                for j in job_views) / len(job_views)
        )
    elif media.status == MediaStatus.FAILED:
        progress = 100
    else:
        progress = 0

    return {
        "media_id": str(media.id),
        "project_id": str(media.project_id),
        "status": media.status.value,
        "progress_percent": progress,
        "queued_or_running": is_inflight(media.id),
        "error_message": media.error_message,
        "jobs": job_views,
        **derivative_readiness(media),
    }
