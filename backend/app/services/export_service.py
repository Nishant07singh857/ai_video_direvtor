"""
Export rendering service.
Handles high-quality final export renders.
"""

import uuid
import os
import asyncio
import logging
from typing import Optional, List, Dict, Any
from datetime import datetime, UTC
from dataclasses import dataclass

from sqlalchemy import select, update

from app.core import database
from app.core.outbox import stage_render_dispatch
from app.services.storage import get_storage_service
from app.services.preview_service import (
    execute_cached_or_hw_fallback_render,
    fill_missing_clip_storage_keys,
)
from app.models import Project, Timeline, TimelineStatus, RenderJob, RenderPreset, RenderJobType, RenderJobStatus, MediaAsset
from video_engine.rendering.ffmpeg_renderer import create_ffmpeg_renderer
from video_engine.rendering.timeline_to_ffmpeg import TimelineCompiler, ResolvedClip
from app.core.timeline import normalize_timeline, validate_timeline
from app.core.config import settings

logger = logging.getLogger(__name__)


@dataclass
class ExportResult:
    """Result of an export render."""
    success: bool
    render_job: Optional[RenderJob] = None
    output_path: Optional[str] = None
    error: Optional[str] = None


class ExportService:
    """Service for generating export renders."""

    def __init__(self):
        self._compiler = TimelineCompiler()
        self._renderer = create_ffmpeg_renderer(
            settings.FFMPEG_PATH or "ffmpeg",
            settings.FFPROBE_PATH or "ffprobe",
        )

    @property
    def _storage(self):
        return get_storage_service()

    async def create_export_job(
        self,
        project_id: uuid.UUID,
        timeline_id: uuid.UUID,
        user_id: uuid.UUID,
        preset_id: Optional[uuid.UUID] = None,
    ) -> ExportResult:
        """Create and queue an export render job."""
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
                return ExportResult(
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
                return ExportResult(
                    success=False,
                    error="Timeline not found",
                )

            # Get preset
            if preset_id:
                preset_result = await db.execute(
                    select(RenderPreset).where(RenderPreset.id == preset_id)
                )
                preset = preset_result.scalar_one_or_none()
                if not preset:
                    return ExportResult(
                        success=False,
                        error="Export preset not found",
                    )
            else:
                # Use default export preset for project platform
                platform = project.platform or "generic"
                from video_engine.rendering.export import ExportPlatform, get_default_preset
                try:
                    platform_enum = ExportPlatform(platform.lower())
                except ValueError:
                    platform_enum = ExportPlatform.GENERIC
                default_preset = get_default_preset(platform_enum)

                preset_result = await db.execute(
                    select(RenderPreset).where(RenderPreset.name == default_preset.name)
                )
                preset = preset_result.scalar_one_or_none()
                if not preset:
                    return ExportResult(
                        success=False,
                        error="Default export preset not found",
                    )

            # Create render job
            render_job = RenderJob(
                project_id=project_id,
                timeline_id=timeline_id,
                job_type=RenderJobType.EXPORT,
                preset_id=preset.id,
                status=RenderJobStatus.QUEUED,
                progress=0,
            )
            db.add(render_job)
            stage_render_dispatch(db, render_job)
            await db.commit()
            await db.refresh(render_job)

            return ExportResult(
                success=True,
                render_job=render_job,
            )

    async def execute_export_render(
        self,
        render_job_id: uuid.UUID,
        progress_callback: Optional[callable] = None,
    ) -> ExportResult:
        """Execute the export render synchronously (for local dev)."""
        async with database.async_session_maker() as db:
            # Get render job
            job_result = await db.execute(
                select(RenderJob).where(RenderJob.id == render_job_id)
            )
            render_job = job_result.scalar_one_or_none()
            if not render_job:
                return ExportResult(success=False, error="Render job not found")

            claim = await db.execute(
                update(RenderJob)
                .where(RenderJob.id == render_job_id, RenderJob.status == RenderJobStatus.QUEUED)
                .values(status=RenderJobStatus.RUNNING, started_at=datetime.now(UTC), progress=0,
                        error_message=None)
            )
            await db.commit()
            if claim.rowcount != 1:
                await db.refresh(render_job)
                return ExportResult(success=False, render_job=render_job,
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

                # Get preset
                preset_result = await db.execute(
                    select(RenderPreset).where(RenderPreset.id == render_job.preset_id)
                )
                preset = preset_result.scalar_one_or_none()
                if not preset:
                    raise ValueError("Export preset not found")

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
                output_storage_key = f"projects/{render_job.project_id}/renders/{render_job.id}/export.mp4"
                output_path = self._storage.get_path(output_storage_key)

                # Get export settings from preset (use usable runtime GPU hwaccel if available)
                export_settings = {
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
                    "audio_sample_rate": 48000,
                    "container": preset.container,
                }
                try:
                    from app.api.rendering import _probe_ffmpeg_encoders
                    caps = _probe_ffmpeg_encoders()
                    if not export_settings.get("hwaccel") and caps.get("recommended_hwaccel"):
                        export_settings["hwaccel"] = caps["recommended_hwaccel"]
                except Exception:
                    pass

                # Execute cached hit or FFmpeg export with automatic software fallback
                result = await execute_cached_or_hw_fallback_render(
                    db=db,
                    storage=self._storage,
                    compiler=self._compiler,
                    service_obj=self,
                    render_job=render_job,
                    timeline=timeline,
                    canonical_timeline=canonical_timeline,
                    resolved_clips=resolved_clips,
                    render_settings=export_settings,
                    job_type_label=f"export:{preset.id}",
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
                        return ExportResult(success=False, render_job=render_job,
                                            error=f"Render ended with job status {render_job.status.value}")
                    await db.refresh(render_job)

                    # Update timeline status
                    timeline.status = TimelineStatus.EXPORTED
                    timeline.render_path = output_storage_key

                    await db.commit()

                    return ExportResult(
                        success=True,
                        render_job=render_job,
                        output_path=output_path,
                    )
                else:
                    await db.execute(update(RenderJob).where(
                        RenderJob.id == render_job_id, RenderJob.status == RenderJobStatus.RUNNING
                    ).values(status=RenderJobStatus.FAILED, error_message=result.error_message,
                             completed_at=datetime.now(UTC)))
                    await self._cleanup_output(output_storage_key)
                    await db.commit()
                    await db.refresh(render_job)

                    return ExportResult(
                        success=False,
                        render_job=render_job,
                        error=result.error_message,
                    )

            except Exception as e:
                logger.exception("Export render %s failed", render_job_id)
                error_msg = str(e)
                try:
                    await db.rollback()
                except Exception:
                    pass
                await db.execute(update(RenderJob).where(
                    RenderJob.id == render_job_id, RenderJob.status == RenderJobStatus.RUNNING
                ).values(status=RenderJobStatus.FAILED, error_message=error_msg,
                         completed_at=datetime.now(UTC)))
                await self._cleanup_output(output_storage_key)
                await db.commit()
                render_job = (await db.execute(select(RenderJob).where(RenderJob.id == render_job_id))).scalar_one_or_none()

                return ExportResult(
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
                # Images have no source duration (old rows may carry
                # ffprobe's 0.04s); a still can hold any slot length.
                if (getattr(asset, "media_type", None) is not None
                        and str(asset.media_type.value).lower() != "image"
                        and asset.duration is not None
                        and source_end > float(asset.duration) + 1e-6):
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
                    source_duration=source_end - source_start,
                    timeline_start=timeline_start,
                    timeline_end=timeline_end,
                    timeline_duration=timeline_end - timeline_start,
                    sequence_order=sequence_order,
                    properties=clip_props,
                    track_index=layer_index,
                ))

        resolved.sort(key=lambda c: (c.track_type, c.track_index, c.timeline_start, c.sequence_order))
        return resolved


def get_export_service(): return ExportService()

