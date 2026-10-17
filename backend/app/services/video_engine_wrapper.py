"""
Video Engine Wrapper — Phase 25 (Continuous Learning & Engine Integration).
Coordinates execution between timeline compilation, FFmpegRenderer, and RLHF learning loop.
Logs all FFmpeg failures to the RLHF engine and records ErrorEvent instances in the database.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.core.config import settings
from app.models.error_event import ErrorEvent, ErrorEventType

import sys
from pathlib import Path
_ROOT_DIR = Path(__file__).resolve().parent.parent.parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

try:
    from backend.app.services.rlhf_learning_loop import get_learning_engine
except ImportError:
    from app.services.rlhf_learning_loop import get_learning_engine

from video_engine.rendering.ffmpeg_renderer import (
    FFmpegRenderer,
    RenderResult,
    create_ffmpeg_renderer,
)

logger = logging.getLogger(__name__)


class VideoEngineWrapper:
    """
    Wrapper for FFmpeg and video engine rendering operations with failure interception,
    RLHF continuous learning loop logging, and ErrorEvent persistence.
    """

    def __init__(self, renderer: Optional[FFmpegRenderer] = None):
        self._renderer = renderer or create_ffmpeg_renderer(
            ffmpeg_path=settings.FFMPEG_PATH or "ffmpeg",
            ffprobe_path=settings.FFPROBE_PATH or "ffprobe",
            timeout=getattr(settings, "RENDER_TIMEOUT_SECONDS", 1800),
        )

    async def render_timeline(
        self,
        timeline_id: str | UUID,
        ffmpeg_command_string: str,
        output_path: str,
        inputs: Optional[List[str]] = None,
        input_options: Optional[List[List[str]]] = None,
        filter_complex: Optional[str] = None,
        output_mapping: Optional[List[str]] = None,
        output_options: Optional[List[str]] = None,
        total_duration: Optional[float] = None,
        project_id: Optional[str | UUID] = None,
        db: Optional[AsyncSession] = None,
        progress_callback: Optional[Any] = None,
    ) -> RenderResult:
        """
        Execute video rendering with automated error capture and diagnostics.
        """
        try:
            result = await self._renderer.render(
                inputs=inputs or [],
                input_options=input_options or [],
                filter_complex=filter_complex or "",
                output_mapping=output_mapping or [],
                output_options=output_options or [],
                output_path=output_path,
                total_duration=total_duration,
                progress_callback=progress_callback,
            )

            if not result.success:
                raise RuntimeError(result.error_message or "FFmpeg rendering failed")

            return result

        except Exception as e:
            logger.error("FFmpeg render failure on timeline %s: %s", timeline_id, e)

            # Wire RLHF Learning Loop to log FFmpeg failures:
            engine = get_learning_engine()
            await engine.log_render_failure(
                timeline_id=str(timeline_id),
                error_msg=str(e),
                ffmpeg_cmd=ffmpeg_command_string,
            )

            # Also create an ErrorEvent DB record when a render fails:
            await self._record_error_event(
                timeline_id=str(timeline_id),
                error_msg=str(e),
                ffmpeg_command_string=ffmpeg_command_string,
                project_id=project_id,
                db=db,
            )
            raise

    async def _record_error_event(
        self,
        timeline_id: str,
        error_msg: str,
        ffmpeg_command_string: str,
        project_id: Optional[str | UUID] = None,
        db: Optional[AsyncSession] = None,
    ) -> None:
        """Create and persist an ErrorEvent database record."""
        proj_uuid: Optional[uuid.UUID] = None
        if project_id:
            try:
                proj_uuid = UUID(str(project_id))
            except ValueError:
                proj_uuid = None

        error_event = ErrorEvent(
            id=uuid.uuid4(),
            project_id=proj_uuid,
            event_type=ErrorEventType.FFMPEG_ERROR,
            error_message=error_msg,
            context_json={
                "timeline_id": str(timeline_id),
                "ffmpeg_cmd": ffmpeg_command_string,
            },
            resolved=False,
        )

        try:
            if db is not None:
                db.add(error_event)
                await db.commit()
            else:
                async with database.async_session_maker() as session:
                    session.add(error_event)
                    await session.commit()
        except Exception as db_exc:
            logger.warning("Failed to commit ErrorEvent DB record: %s", db_exc)


# Singleton instance
_wrapper: Optional[VideoEngineWrapper] = None


def get_video_engine_wrapper() -> VideoEngineWrapper:
    global _wrapper
    if _wrapper is None:
        _wrapper = VideoEngineWrapper()
    return _wrapper
