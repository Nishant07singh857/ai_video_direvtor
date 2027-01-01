"""
Preview rendering service.
Handles fast, low-resolution preview renders.
"""

import uuid
import os
import json
import time
import shutil
import hashlib
import asyncio
import logging
from pathlib import Path
from typing import Optional, List, Dict, Any
from datetime import datetime, UTC
from dataclasses import dataclass

from sqlalchemy import select, update

from app.core import database
from app.core.outbox import stage_render_dispatch
from app.models import Project, Timeline, TimelineStatus, RenderJob, RenderPreset, RenderJobType, RenderJobStatus, MediaAsset
from app.models.rendering import RenderCache
from video_engine.rendering.ffmpeg_renderer import create_ffmpeg_renderer, RenderResult
from video_engine.rendering.timeline_to_ffmpeg import TimelineCompiler, ResolvedClip
from video_engine.rendering.preview import get_preview_settings, timeline_preview_dimensions
from app.services.storage import get_storage_service
from app.core.timeline import normalize_timeline, validate_timeline
from app.core.config import settings

logger = logging.getLogger(__name__)


def compute_render_cache_key(
    job_type: str,
    timeline_json: Dict[str, Any],
    render_settings: Dict[str, Any],
) -> str:
    """Compute a deterministic cache key across job type, timeline state, and output profile."""
    payload = {
        "job_type": job_type,
        "timeline": timeline_json,
        "settings": render_settings,
    }
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def fill_missing_clip_storage_keys(
    canonical_timeline: Dict[str, Any], project_id: uuid.UUID, db
) -> Dict[str, Any]:
    """Resolve ``media_asset_id`` -> ``storage_key`` server-side, in place.

    A client building clips by raw PATCH may only know the media asset id
    (historically the media API did not expose ``storage_key`` at all);
    such clips failed render validation with "has no source storage key"
    even though the asset belongs to the project. Fill only *missing*
    keys from project-owned assets -- an explicitly wrong key is left
    untouched so the resolver still rejects it.
    """
    missing_ids = set()
    for track in canonical_timeline.get("tracks", []):
        if not isinstance(track, dict):
            continue
        for clip in track.get("clips", []):
            if not isinstance(clip, dict):
                continue
            source = clip.get("source")
            if isinstance(source, dict) and not source.get("storage_key") and source.get("media_asset_id"):
                missing_ids.add(str(source["media_asset_id"]))
    if not missing_ids:
        return canonical_timeline

    assets_result = await db.execute(
        select(MediaAsset).where(MediaAsset.project_id == project_id)
    )
    assets = {
        str(asset.id): asset
        for asset in assets_result.scalars().all()
        if str(asset.id) in missing_ids
    }
    for track in canonical_timeline.get("tracks", []):
        if not isinstance(track, dict):
            continue
        for clip in track.get("clips", []):
            if not isinstance(clip, dict):
                continue
            source = clip.get("source")
            if isinstance(source, dict) and not source.get("storage_key"):
                asset = assets.get(str(source.get("media_asset_id")))
                if asset is not None:
                    source["storage_key"] = asset.storage_key
    return canonical_timeline


async def preview_settings_for_timeline(
    canonical_timeline: Dict[str, Any], project_id: uuid.UUID, db
) -> Dict[str, Any]:
    """Preview settings preserving timeline aspect (vertical stays vertical).

    Falls back to the first video clip's asset dimensions when the
    timeline itself declares no resolution/aspect, then to 640x360.
    """
    if timeline_preview_dimensions(canonical_timeline) is not None:
        return get_preview_settings(canonical_timeline).to_dict()

    assets_result = await db.execute(
        select(MediaAsset).where(MediaAsset.project_id == project_id)
    )
    assets = {str(asset.id): asset for asset in assets_result.scalars().all()}
    for track in canonical_timeline.get("tracks", []):
        if not isinstance(track, dict) or track.get("type", "video") != "video":
            continue
        for clip in track.get("clips", []):
            if not isinstance(clip, dict):
                continue
            source = clip.get("source") if isinstance(clip.get("source"), dict) else {}
            asset = assets.get(str(source.get("media_asset_id")))
            if asset is not None and asset.width and asset.height:
                return get_preview_settings(
                    {"resolution_width": asset.width, "resolution_height": asset.height}
                ).to_dict()
    return get_preview_settings().to_dict()


async def execute_cached_or_hw_fallback_render(
    *,
    db,
    storage,
    compiler: TimelineCompiler,
    service_obj,
    render_job: RenderJob,
    timeline: Timeline,
    canonical_timeline: Dict[str, Any],
    resolved_clips: List[ResolvedClip],
    render_settings: Dict[str, Any],
    job_type_label: str,
    output_storage_key: str,
    output_path: str,
    progress_callback: Optional[callable] = None,
) -> RenderResult:
    """Serve valid RenderCache hits or execute FFmpeg with hardware->software fallback."""
    cache_key = compute_render_cache_key(job_type_label, canonical_timeline, render_settings)
    renderer = create_ffmpeg_renderer(
        settings.FFMPEG_PATH or "ffmpeg",
        settings.FFPROBE_PATH or "ffprobe",
    )
    service_obj._renderer = renderer

    # 1. Check valid RenderCache hit
    cached_row = (
        await db.execute(
            select(RenderCache)
            .where(
                RenderCache.project_id == render_job.project_id,
                RenderCache.timeline_id == timeline.id,
                RenderCache.cache_key == cache_key,
                RenderCache.is_valid.is_(True),
            )
            .order_by(RenderCache.updated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if cached_row:
        src_path = storage.get_path(cached_row.storage_key)
        if await asyncio.to_thread(os.path.isfile, src_path):
            src_size = await asyncio.to_thread(os.path.getsize, src_path)
            if src_size > 0:
                await asyncio.to_thread(Path(output_path).parent.mkdir, parents=True, exist_ok=True)
                if os.path.abspath(src_path) != os.path.abspath(output_path):
                    await asyncio.to_thread(shutil.copy2, src_path, output_path)
                meta = await renderer._probe_output(output_path)
                if meta.get("has_video") and (meta.get("duration") or 0) > 0:
                    render_job.ffmpeg_cmd = f"CACHE_HIT:{cache_key[:16]}"
                    await db.commit()
                    return RenderResult(
                        success=True,
                        output_path=output_path,
                        duration=meta["duration"],
                        file_size=src_size,
                        width=meta.get("width"),
                        height=meta.get("height"),
                        fps=meta.get("fps"),
                        video_codec=meta.get("video_codec"),
                        audio_codec=meta.get("audio_codec"),
                        bitrate=meta.get("bitrate"),
                        ffmpeg_cmd=render_job.ffmpeg_cmd,
                    )

    # 2. Cache miss -> run FFmpeg (trying usable hwaccel if configured, falling back to CPU libx264)
    attempt_configs: List[Dict[str, Any]] = [dict(render_settings)]
    if render_settings.get("hwaccel"):
        sw_fallback = dict(render_settings)
        sw_fallback["hwaccel"] = None
        if str(sw_fallback.get("video_codec", "")).endswith(("_nvenc", "_qsv", "_amf", "_videotoolbox")):
            sw_fallback["video_codec"] = "libx264"
        attempt_configs.append(sw_fallback)

    result: Optional[RenderResult] = None
    for idx, cfg in enumerate(attempt_configs):
        compile_result = compiler.compile(
            timeline_json=canonical_timeline,
            resolved_clips=resolved_clips,
            output_settings=cfg,
        )
        render_job.ffmpeg_cmd = " ".join([
            "ffmpeg", "-y",
            *[opt for clip_opts in compile_result.ffmpeg_inputs.input_options for opt in clip_opts],
            *[f"-i {inp}" for inp in compile_result.ffmpeg_inputs.inputs],
            f"-filter_complex {compile_result.ffmpeg_inputs.filter_complex}",
            *compile_result.ffmpeg_inputs.output_mapping,
            *compile_result.ffmpeg_inputs.output_options,
            output_path,
        ])
        await db.commit()

        attempt_renderer = create_ffmpeg_renderer(
            settings.FFMPEG_PATH or "ffmpeg",
            settings.FFPROBE_PATH or "ffprobe",
        )
        service_obj._renderer = attempt_renderer
        progress_wrapper = build_db_progress_callback(
            db=db,
            render_job=render_job,
            renderer=attempt_renderer,
            external_callback=progress_callback,
        )
        result = await attempt_renderer.render(
            inputs=compile_result.ffmpeg_inputs.inputs,
            input_options=compile_result.ffmpeg_inputs.input_options,
            filter_complex=compile_result.ffmpeg_inputs.filter_complex,
            output_mapping=compile_result.ffmpeg_inputs.output_mapping,
            output_options=compile_result.ffmpeg_inputs.output_options,
            output_path=output_path,
            total_duration=compile_result.total_duration,
            progress_callback=progress_wrapper,
            db=None,
            job_id=None,
            render_job=None,
        )
        if result.success or idx == len(attempt_configs) - 1:
            break
        logger.warning("Hardware render failed (%s), retrying with software fallback", result.error_message)

    assert result is not None
    if result.success:
        existing_cache = (
            await db.execute(
                select(RenderCache).where(
                    RenderCache.project_id == render_job.project_id,
                    RenderCache.timeline_id == timeline.id,
                    RenderCache.cache_key == cache_key,
                ).limit(1)
            )
        ).scalar_one_or_none()
        if existing_cache:
            existing_cache.storage_key = output_storage_key
            existing_cache.size_bytes = result.file_size
            existing_cache.is_valid = True
        else:
            db.add(
                RenderCache(
                    project_id=render_job.project_id,
                    timeline_id=timeline.id,
                    cache_key=cache_key,
                    storage_key=output_storage_key,
                    size_bytes=result.file_size,
                    is_valid=True,
                )
            )
        await db.commit()
    return result


def build_db_progress_callback(
    *,
    db,
    render_job: RenderJob,
    renderer,
    external_callback: Optional[callable] = None,
    min_interval_sec: float = 0.5,
):
    """Build a serialized, throttled FFmpeg progress callback bound to one AsyncSession."""
    lock = asyncio.Lock()
    last_progress = -1
    last_update_ts = 0.0

    async def progress_wrapper(prog):
        nonlocal last_progress, last_update_ts
        progress = max(0, min(99, int(prog.progress_percent)))
        now = time.monotonic()
        if progress == last_progress:
            return
        if progress < 99 and (now - last_update_ts) < min_interval_sec:
            return

        async with lock:
            now = time.monotonic()
            if progress == last_progress:
                return
            if progress < 99 and (now - last_update_ts) < min_interval_sec:
                return
            state = await db.execute(
                select(RenderJob.status).where(RenderJob.id == render_job.id)
            )
            current_status = state.scalar_one_or_none()
            if current_status == RenderJobStatus.CANCELLED:
                renderer.cancel()
                return
            if current_status != RenderJobStatus.RUNNING:
                return
            await db.execute(
                update(RenderJob)
                .where(RenderJob.id == render_job.id, RenderJob.status == RenderJobStatus.RUNNING)
                .values(progress=progress)
            )
            await db.commit()
            render_job.progress = progress
            last_progress = progress
            last_update_ts = now

        if external_callback:
            callback_result = external_callback(prog)
            if hasattr(callback_result, "__await__"):
                await callback_result

    return progress_wrapper


@dataclass
class PreviewResult:
    """Result of a preview render."""
    success: bool
    render_job: Optional[RenderJob] = None
    output_path: Optional[str] = None
    error: Optional[str] = None


class PreviewService:
    """Service for generating preview renders."""

    def __init__(self):
        self._compiler = TimelineCompiler()
        self._renderer = create_ffmpeg_renderer(
            settings.FFMPEG_PATH or "ffmpeg",
            settings.FFPROBE_PATH or "ffprobe",
        )

    @property
    def _storage(self):
        return get_storage_service()

    async def create_preview_job(
        self,
        project_id: uuid.UUID,
        timeline_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> PreviewResult:
        """Create and queue a preview render job."""
        async with database.async_session_maker() as db:
            # Verify project ownership
            project_result = await db.execute(
                select(Project).where(
                    Project.id == project_id,
                    Project.user_id == user_id,
                )
            )
            project = project_result.scalar_one_or_none()
            if not project:
                return PreviewResult(
                    success=False,
                    error="Project not found or access denied",
                )

            # Get timeline
            timeline_result = await db.execute(
                select(Timeline).where(
                    Timeline.id == timeline_id,
                    Timeline.project_id == project_id,
                )
            )
            timeline = timeline_result.scalar_one_or_none()
            if not timeline:
                return PreviewResult(
                    success=False,
                    error="Timeline not found",
                )

            # Get preview preset
            preset_result = await db.execute(
                select(RenderPreset).where(
                    RenderPreset.name == "Preview (Fast)",
                )
            )
            preset = preset_result.scalar_one_or_none()
            if not preset:
                return PreviewResult(
                    success=False,
                    error="Preview preset not found",
                )

            # Create render job
            render_job = RenderJob(
                project_id=project_id,
                timeline_id=timeline_id,
                job_type=RenderJobType.PREVIEW,
                preset_id=preset.id,
                status=RenderJobStatus.QUEUED,
                progress=0,
            )
            db.add(render_job)
            stage_render_dispatch(db, render_job)
            await db.commit()
            await db.refresh(render_job)

            return PreviewResult(
                success=True,
                render_job=render_job,
            )

    async def execute_preview_render(
        self,
        render_job_id: uuid.UUID,
        progress_callback: Optional[callable] = None,
    ) -> PreviewResult:
        """Execute the preview render synchronously (for local dev)."""
        async with database.async_session_maker() as db:
            # Get render job
            job_result = await db.execute(
                select(RenderJob).where(RenderJob.id == render_job_id)
            )
            render_job = job_result.scalar_one_or_none()
            if not render_job:
                return PreviewResult(success=False, error="Render job not found")

            # Claim atomically. A duplicate Celery delivery must not execute the same job.
            claim = await db.execute(
                update(RenderJob)
                .where(RenderJob.id == render_job_id, RenderJob.status == RenderJobStatus.QUEUED)
                .values(status=RenderJobStatus.RUNNING, started_at=datetime.now(UTC), progress=0,
                        error_message=None)
            )
            await db.commit()
            if claim.rowcount != 1:
                await db.refresh(render_job)
                return PreviewResult(success=False, render_job=render_job,
                                     error=f"Render job is not queued (status: {render_job.status.value})")
            await db.refresh(render_job)

            output_storage_key: Optional[str] = None
            try:
                # Get timeline
                timeline_result = await db.execute(
                    select(Timeline).where(Timeline.id == render_job.timeline_id)
                )
                timeline = timeline_result.scalar_one_or_none()
                if not timeline:
                    raise ValueError("Timeline not found")

                canonical_timeline = normalize_timeline(timeline.timeline_json)
                await fill_missing_clip_storage_keys(
                    canonical_timeline, render_job.project_id, db
                )
                timeline_errors = validate_timeline(canonical_timeline)
                if timeline_errors:
                    raise ValueError("Timeline validation failed: " + "; ".join(timeline_errors))
                timeline.timeline_json = canonical_timeline
                # Resolve clips
                resolved_clips = await self._resolve_clips(canonical_timeline, render_job.project_id, db)

                if not resolved_clips:
                    raise ValueError("No valid clips in timeline")

                # Prepare output path
                output_storage_key = f"projects/{render_job.project_id}/renders/{render_job.id}/preview.mp4"
                output_path = self._storage.get_path(output_storage_key)

                # Get preview settings (auto-use usable runtime GPU hwaccel if available).
                # Aspect follows the timeline: vertical timelines preview
                # vertical (e.g. 360x640), not letterboxed 640x360.
                preview_settings = await preview_settings_for_timeline(
                    canonical_timeline, render_job.project_id, db
                )
                try:
                    from app.api.rendering import _probe_ffmpeg_encoders
                    caps = _probe_ffmpeg_encoders()
                    if not preview_settings.get("hwaccel") and caps.get("recommended_hwaccel"):
                        preview_settings["hwaccel"] = caps["recommended_hwaccel"]
                except Exception:
                    pass

                # Execute cached hit or FFmpeg render with automatic software fallback
                result = await execute_cached_or_hw_fallback_render(
                    db=db,
                    storage=self._storage,
                    compiler=self._compiler,
                    service_obj=self,
                    render_job=render_job,
                    timeline=timeline,
                    canonical_timeline=canonical_timeline,
                    resolved_clips=resolved_clips,
                    render_settings=preview_settings,
                    job_type_label="preview",
                    output_storage_key=output_storage_key,
                    output_path=output_path,
                    progress_callback=progress_callback,
                )

                if result.success:
                    # Update render job
                    transition = await db.execute(update(RenderJob).where(
                        RenderJob.id == render_job_id, RenderJob.status == RenderJobStatus.RUNNING
                    ).values(status=RenderJobStatus.COMPLETED, progress=100,
                             completed_at=datetime.now(UTC), output_storage_key=output_storage_key,
                             output_size=result.file_size, duration=result.duration,
                             width=result.width, height=result.height,
                             fps=int(result.fps) if result.fps else None,
                             video_codec=result.video_codec, bitrate=result.bitrate))
                    if transition.rowcount != 1:
                        await self._cleanup_output(output_storage_key)
                        await db.rollback()
                        render_job = (await db.execute(select(RenderJob).where(RenderJob.id == render_job_id))).scalar_one()
                        return PreviewResult(success=False, render_job=render_job,
                                             error=f"Render ended with job status {render_job.status.value}")
                    await db.refresh(render_job)

                    # Update timeline status
                    timeline.status = TimelineStatus.RENDERED
                    timeline.render_path = output_storage_key

                    await db.commit()

                    return PreviewResult(
                        success=True,
                        render_job=render_job,
                        output_path=output_path,
                    )
                else:
                    transition = await db.execute(update(RenderJob).where(
                        RenderJob.id == render_job_id, RenderJob.status == RenderJobStatus.RUNNING
                    ).values(status=RenderJobStatus.FAILED, error_message=result.error_message,
                             completed_at=datetime.now(UTC)))
                    await self._cleanup_output(output_storage_key)
                    await db.commit()
                    await db.refresh(render_job)

                    return PreviewResult(
                        success=False,
                        render_job=render_job,
                        error=result.error_message,
                    )

            except Exception as e:
                logger.exception("Preview render %s failed", render_job_id)
                error_msg = str(e)
                try:
                    await db.rollback()
                except Exception:
                    pass
                transition = await db.execute(update(RenderJob).where(
                    RenderJob.id == render_job_id, RenderJob.status == RenderJobStatus.RUNNING
                ).values(status=RenderJobStatus.FAILED, error_message=error_msg,
                         completed_at=datetime.now(UTC)))
                await self._cleanup_output(output_storage_key)
                await db.commit()
                render_job = (await db.execute(select(RenderJob).where(RenderJob.id == render_job_id))).scalar_one_or_none()

                return PreviewResult(
                    success=False,
                    render_job=render_job,
                    error=error_msg,
                )

    async def _cleanup_output(self, storage_key: Optional[str]) -> None:
        """Remove partial output whenever a render does not complete."""
        if not storage_key:
            return
        try:
            await asyncio.to_thread(self._storage.delete, storage_key)
        except Exception:
            # The job status is authoritative; cleanup is best effort.
            pass

    async def _resolve_clips(self, timeline_json: Dict[str, Any], project_id: uuid.UUID, db) -> List[Any]:
        """Resolve timeline clips to source file paths.

        Normalising here (idempotent) guarantees legacy top-level
        effects/compositing/mixer settings are lifted into
        clip["properties"] — the only place the compiler reads — even if a
        caller hands this resolver an un-normalised timeline.
        """
        timeline_json = normalize_timeline(timeline_json)
        assets_result = await db.execute(select(MediaAsset).where(MediaAsset.project_id == project_id))
        assets = {str(asset.id): asset for asset in assets_result.scalars().all()}
        resolved = []

        tracks = timeline_json.get("tracks", [])
        for track_index, track in enumerate(tracks):
            track_type = track.get("type", "video")
            try:
                layer_index = int(track.get("track_index", track_index) or track_index)
            except (TypeError, ValueError):
                raise ValueError(f"Track {track.get('id', track_index)} has invalid track_index")
            if layer_index < 0:
                raise ValueError(f"Track {track.get('id', track_index)} has invalid track_index")
            clips = track.get("clips", [])

            for clip_order, clip in enumerate(clips):
                if not isinstance(clip, dict):
                    raise ValueError(f"Invalid clip in track {track.get('id', track_index)}")
                source = clip.get("source", {})
                if not isinstance(source, dict):
                    raise ValueError(f"Clip {clip.get('id', clip_order)} has invalid source")
                asset_id = source.get("media_asset_id")
                storage_key = source.get("storage_key")
                asset = assets.get(str(asset_id)) if asset_id else None
                if asset is None or not storage_key or asset.storage_key != storage_key:
                    raise ValueError(f"Clip {clip.get('id', clip_order)} does not reference project media")
                source_path = self._storage.get_path(asset.storage_key)
                if not os.path.isfile(source_path):
                    raise ValueError(f"Media file is missing for clip {clip.get('id', clip_order)}")
                try:
                    source_start = float(clip.get("source_start", 0))
                    source_end = float(clip.get("source_end", 0))
                    timeline_start = float(clip.get("timeline_start", 0))
                    timeline_end = float(clip.get("timeline_end", 0))
                except (TypeError, ValueError):
                    raise ValueError(f"Clip {clip.get('id', clip_order)} has invalid timing")
                import math
                if not all(math.isfinite(v) for v in (source_start, source_end, timeline_start, timeline_end)):
                    raise ValueError(f"Clip {clip.get('id', clip_order)} has non-finite timing")
                if source_start < 0 or source_end <= source_start or timeline_start < 0 or timeline_end <= timeline_start:
                    raise ValueError(f"Clip {clip.get('id', clip_order)} has invalid timing")
                source_duration = source_end - source_start
                timeline_duration = timeline_end - timeline_start
                for field, declared, actual in (
                    ("source_duration", clip.get("source_duration", source.get("duration")), source_duration),
                    ("timeline_duration", clip.get("timeline_duration", clip.get("duration")), timeline_duration),
                ):
                    if declared is not None:
                        try:
                            declared = float(declared)
                        except (TypeError, ValueError):
                            raise ValueError(f"Clip {clip.get('id', clip_order)} has invalid {field}")
                        if not math.isfinite(declared) or declared <= 0 or not math.isclose(declared, actual, abs_tol=1e-4):
                            raise ValueError(f"Clip {clip.get('id', clip_order)} has inconsistent {field}")
                if asset.duration is not None and source_end > float(asset.duration) + 1e-6:
                    raise ValueError(f"Clip {clip.get('id', clip_order)} exceeds source duration")

                try:
                    sequence_order = int(clip.get("sequence_order", clip_order) or clip_order)
                except (TypeError, ValueError):
                    raise ValueError(f"Clip {clip.get('id', clip_order)} has invalid sequence_order")
                if sequence_order < 0 or not isinstance(clip.get("properties", {}), dict):
                    raise ValueError(f"Clip {clip.get('id', clip_order)} has invalid ordering or properties")
                clip_props = dict(clip.get("properties", {}))
                if clip_props.get("background"):
                    from app.services.background_service import (
                        stamp_background_path)
                    stamp_background_path(clip_props, assets,
                                          self._storage)
                resolved.append(ResolvedClip(
                    clip_id=str(clip.get("id", str(uuid.uuid4()))),
                    track_type=track_type,
                    source_path=source_path,
                    source_start=source_start,
                    source_end=source_end,
                    source_duration=source_duration,
                    timeline_start=timeline_start,
                    timeline_end=timeline_end,
                    timeline_duration=timeline_duration,
                    sequence_order=sequence_order,
                    properties=clip_props,
                    track_index=layer_index,
                ))

        resolved.sort(key=lambda c: (c.track_type, c.track_index, c.timeline_start, c.sequence_order))
        return resolved


def get_preview_service(): return PreviewService()

