import asyncio
import os
import uuid
from enum import Enum as PyEnum
from pathlib import Path
from typing import Optional

from sqlalchemy import select

from app.core import database
from app.core.config import settings
from app.models import MediaAsset, MediaStatus
from app.services.storage import get_storage_service
from video_engine.ingestion.processor import MediaProcessor


class ProcessingTaskType(str, PyEnum):
    METADATA_EXTRACTION = "metadata_extraction"
    THUMBNAIL_GENERATION = "thumbnail_generation"
    PROXY_GENERATION = "proxy_generation"


async def generate_proxy(media_id: str, source_path: str, output_dir: str) -> str:
    """Uses FFmpeg to create a low-res 720p proxy:
    -vf scale=1280:720 -c:v libx264 -crf 28 -preset fast -c:a aac -b:a 128k
    Saves to media/projects/{project_id}/proxy/{media_id}_proxy.mp4 and returns the proxy file path.
    """
    ffmpeg_path = settings.FFMPEG_PATH or os.getenv("FFMPEG_PATH", "ffmpeg") or "ffmpeg"

    out_p = Path(output_dir)
    if out_p.suffix.lower() == ".mp4":
        proxy_file = out_p
    elif out_p.name == "proxy":
        proxy_file = out_p / f"{media_id}_proxy.mp4"
    else:
        proxy_file = out_p / "proxy" / f"{media_id}_proxy.mp4"

    proxy_file.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg_path,
        "-y",
        "-i", str(source_path),
        "-vf", "scale=1280:720",
        "-c:v", "libx264",
        "-crf", "28",
        "-preset", "fast",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(proxy_file),
    ]

    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()

    if process.returncode != 0:
        err_msg = stderr.decode(errors="replace")
        # Retry without audio if audio mapping failed (e.g., input has no audio stream)
        if "audio" in err_msg.lower() or "aac" in err_msg.lower():
            cmd_no_audio = [
                ffmpeg_path,
                "-y",
                "-i", str(source_path),
                "-vf", "scale=1280:720",
                "-c:v", "libx264",
                "-crf", "28",
                "-preset", "fast",
                "-pix_fmt", "yuv420p",
                "-an",
                "-movflags", "+faststart",
                str(proxy_file),
            ]
            process_retry = await asyncio.create_subprocess_exec(
                *cmd_no_audio,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr_retry = await process_retry.communicate()
            if process_retry.returncode != 0:
                raise RuntimeError(f"FFmpeg proxy generation failed: {stderr_retry.decode(errors='replace')}")
        else:
            raise RuntimeError(f"FFmpeg proxy generation failed: {err_msg}")

    return str(proxy_file)


async def generate_thumbnail(
    source_path: str,
    time_offset: float = 1.0,
    media_id: Optional[str] = None,
    project_id: Optional[str] = None,
    output_path: Optional[str] = None,
) -> str:
    """Extracts a single frame at time_offset seconds using FFmpeg.
    Saves as JPEG to media/projects/{project_id}/thumbnails/{media_id}.jpg and returns the thumbnail path.
    """
    ffmpeg_path = settings.FFMPEG_PATH or os.getenv("FFMPEG_PATH", "ffmpeg") or "ffmpeg"

    if output_path:
        thumb_file = Path(output_path)
    else:
        src = Path(source_path)
        m_id = media_id or src.stem
        p_id = project_id or src.parent.name
        media_root = Path(settings.MEDIA_STORAGE_ROOT)
        thumb_file = media_root / "projects" / p_id / "thumbnails" / f"{m_id}.jpg"

    thumb_file.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg_path,
        "-y",
        "-ss", str(time_offset),
        "-i", str(source_path),
        "-vframes", "1",
        "-q:v", "2",
        "-update", "1",
        str(thumb_file),
    ]

    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()

    if process.returncode != 0:
        # Retry at 0.0 seconds if video is shorter than time_offset
        cmd_fallback = [
            ffmpeg_path,
            "-y",
            "-ss", "0.0",
            "-i", str(source_path),
            "-vframes", "1",
            "-q:v", "2",
            "-update", "1",
            str(thumb_file),
        ]
        process_fb = await asyncio.create_subprocess_exec(
            *cmd_fallback,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr_fb = await process_fb.communicate()
        if process_fb.returncode != 0:
            raise RuntimeError(f"FFmpeg thumbnail generation failed: {stderr_fb.decode(errors='replace')}")

    return str(thumb_file)


class MediaProcessingService:
    """Background media processing service.
    
    This service handles media processing tasks asynchronously.
    Can be integrated with Celery/RQ in the future.
    """
    
    def __init__(self):
        self._processor = MediaProcessor()
        self._storage = get_storage_service()
        self._running = False
        self._task_queue: asyncio.Queue = asyncio.Queue()
    
    async def process_media(self, media_id: uuid.UUID) -> bool:
        """Process a media asset: extract metadata, generate thumbnail and proxy."""
        async with database.async_session_maker() as db:
            result = await db.execute(
                select(MediaAsset).where(MediaAsset.id == media_id)
            )
            media = result.scalar_one_or_none()
            
            if not media:
                return False
            
            media.status = MediaStatus.PROCESSING
            media.error_message = None
            await db.commit()
            
            try:
                file_path = self._storage.get_path(media.storage_key)
                
                if media.media_type.value == "video":
                    metadata = await self._processor.extract_metadata(file_path)
                    
                    media.duration = metadata.duration
                    media.width = metadata.width
                    media.height = metadata.height
                    media.fps = metadata.fps
                    media.video_codec = metadata.video_codec
                    media.audio_codec = metadata.audio_codec
                    media.bitrate = metadata.bitrate
                    
                    # Generate thumbnail & proxy
                    p_id = str(media.project_id)
                    m_id = str(media.id)
                    await generate_thumbnail(file_path, time_offset=1.0, media_id=m_id, project_id=p_id)
                    proxy_dir = Path(settings.MEDIA_STORAGE_ROOT) / "projects" / p_id / "proxy"
                    await generate_proxy(m_id, file_path, str(proxy_dir))
                
                media.status = MediaStatus.READY
                await db.commit()
                return True
                
            except Exception as e:
                media.status = MediaStatus.FAILED
                media.error_message = str(e)
                await db.commit()
                return False
    
    async def start_worker(self):
        """Start the background worker."""
        self._running = True
        while self._running:
            try:
                await asyncio.sleep(1)
            except Exception:
                await asyncio.sleep(5)


# Global instance
_media_processing_service: Optional["MediaProcessingService"] = None

def get_media_processing_service() -> MediaProcessingService:
    global _media_processing_service
    if _media_processing_service is None:
        _media_processing_service = MediaProcessingService()
    return _media_processing_service
