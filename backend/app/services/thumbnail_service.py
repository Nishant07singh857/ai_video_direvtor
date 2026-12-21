"""
ThumbnailService — extract best frames + add text overlay for thumbnail generation.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


class ThumbnailService:
    async def extract_frame(
        self,
        video_path: str,
        timestamp: float,
        output_path: str,
        width: int = 1280,
        height: int = 720,
    ) -> str:
        """Extract a single frame at timestamp, resize to width x height."""
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-ss", str(timestamp), "-i", video_path,
            "-vframes", "1", "-vf",
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
            "-q:v", "2", output_path,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            # ffmpeg exits 0 with no output when timestamp is past the end;
            # that must surface as an error, not exists=false success.
            raise RuntimeError(
                f"Frame extract failed (no frame at {timestamp}s): {stderr.decode(errors='replace')[-300:]}"
            )
        return output_path

    async def find_best_frames(
        self,
        video_path: str,
        count: int = 5,
        output_dir: str | None = None,
    ) -> List[Dict[str, Any]]:
        """Find best thumbnail frames using FFmpeg select filter (scene score)."""
        target_dir = output_dir or tempfile.mkdtemp(prefix="ai_video_director_thumbnails_")
        os.makedirs(target_dir, exist_ok=True)
        out_pattern = os.path.join(target_dir, "thumb_%03d.jpg")
        cmd = [
            "ffmpeg", "-y", "-i", video_path,
            "-vf", "select='gt(scene,0.3)',scale=1280:720:force_original_aspect_ratio=decrease",
            "-fps_mode", "vfr",  # -vsync removed in ffmpeg 9
             "-q:v", "2", "-frames:v", str(count),
            out_pattern,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        produced = [f for f in os.listdir(target_dir) if f.startswith("thumb_")]
        if proc.returncode != 0 or not produced:
            # No scene change above threshold (e.g. static/short clip):
            # fall back to evenly-spaced frames via fps filter. A corrupt
            # input fails here too and surfaces as an explicit error.
            fallback = [
                "ffmpeg", "-y", "-i", video_path,
                "-vf", "fps=1,scale=1280:720:force_original_aspect_ratio=decrease",
                "-q:v", "2", "-frames:v", str(count), out_pattern,
            ]
            proc = await asyncio.create_subprocess_exec(
                *fallback, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
            produced = [f for f in os.listdir(target_dir) if f.startswith("thumb_")]
            if proc.returncode != 0 or not produced:
                raise RuntimeError(f"Best-frames extraction failed: {stderr.decode(errors='replace')[-300:]}")

        frames = []
        for i in range(1, count + 1):
            path = os.path.join(target_dir, f"thumb_{i:03d}.jpg")
            if os.path.exists(path):
                frames.append({"index": i, "path": path, "exists": True})
        return frames

    async def add_text_overlay(
        self,
        image_path: str,
        output_path: str,
        title: str,
        subtitle: str = "",
        font_size: int = 72,
        font_color: str = "white",
    ) -> str:
        """Add text title overlay to a thumbnail image using FFmpeg drawtext."""
        from video_engine.rendering.timeline_to_ffmpeg import TimelineCompiler

        import re as _re

        if not _re.fullmatch(r"[A-Za-z]+|0x[0-9A-Fa-f]{6}(@[0-9.]+)?|#[0-9A-Fa-f]{6}", font_color or ""):
            raise ValueError(f"Invalid font_color '{font_color}'")
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        def _esc(t: str) -> str:
            return (t.replace("\\", "\\\\").replace("'", "").replace('"', "")
                     .replace(":", "\\:").replace("%", "\\%").replace(",", "\\,")
                     .replace(";", "\\;"))
        safe_title = _esc(title)
        safe_sub = _esc(subtitle)

        font_path = TimelineCompiler._resolve_font_path("Arial")
        font_param = (
            f":fontfile='{TimelineCompiler._escape_filter_path(font_path)}'"
            if font_path
            else ""
        )

        filters = [
            "drawbox=x=0:y=ih-200:w=iw:h=200:color=black@0.6:t=fill",
            f"drawtext=text='{safe_title}'{font_param}:fontsize={font_size}:fontcolor={font_color}:"
            "x=(w-text_w)/2:y=h-180:shadowcolor=black:shadowx=2:shadowy=2",
        ]
        if safe_sub:
            filters.append(
                f"drawtext=text='{safe_sub}'{font_param}:fontsize={font_size // 2}:fontcolor=yellow:"
                "x=(w-text_w)/2:y=h-100:shadowcolor=black:shadowx=1:shadowy=1"
            )

        cmd = [
            "ffmpeg", "-y", "-i", image_path,
            "-vf", ",".join(filters),
            "-q:v", "2", output_path,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f"Thumbnail overlay failed: {stderr.decode(errors='replace')[-300:]}")
        return output_path


_svc = None


def get_thumbnail_service() -> ThumbnailService:
    global _svc
    if _svc is None:
        _svc = ThumbnailService()
    return _svc
