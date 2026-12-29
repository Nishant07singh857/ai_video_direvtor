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
            # expansion=none below: % is literal; quotes are escaped,
            # not stripped (stripping changed the title, audit P2-9).
            return (t.replace("\\", "\\\\")
                     .replace("'", "'\\\\\\''")
                     .replace(":", "\\:").replace(",", "\\,")
                     .replace(";", "\\;"))

        font_path = TimelineCompiler._resolve_font_path("Arial")
        font_param = (
            f":fontfile='{TimelineCompiler._escape_filter_path(font_path)}'"
            if font_path
            else ""
        )

        from video_engine.rendering.timeline_to_ffmpeg import (
            wrap_text_for_frame)

        if font_size < 8 or font_size > 400:
            raise ValueError("font_size must be in [8, 400]")
        # Probe the image width so the title wraps to the real frame
        # instead of running off it; fall back to 1280 (thumbnail size).
        img_w = 1280
        try:
            probe = await asyncio.create_subprocess_exec(
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width", "-of", "csv=p=0", image_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE)
            out_b, _ = await asyncio.wait_for(probe.communicate(), timeout=15)
            img_w = int(out_b.decode().strip() or 1280)
        except Exception:
            pass
        title_lines, fitted = wrap_text_for_frame(title, img_w, font_size,
                                                  max_lines=2)
        filters = [
            "drawbox=x=0:y=ih-200:w=iw:h=200:color=black@0.6:t=fill",
        ]
        line_h = fitted * 1.22
        for li, line in enumerate(title_lines or [title]):
            y = 180 - (len(title_lines) - 1 - li) * line_h if title_lines else 180
            filters.append(
                f"drawtext=text='{_esc(line)}':expansion=none{font_param}"
                f":fontsize={fitted}:fontcolor={font_color}"
                f":x=(w-text_w)/2:y=h-{y:g}"
                ":shadowcolor=black:shadowx=2:shadowy=2")
        if subtitle:
            sub_lines, sub_fitted = wrap_text_for_frame(
                subtitle, img_w, max(12, font_size // 2), max_lines=1)
            for line in sub_lines:
                filters.append(
                    f"drawtext=text='{_esc(line)}':expansion=none{font_param}"
                    f":fontsize={sub_fitted}:fontcolor=yellow"
                    ":x=(w-text_w)/2:y=h-100"
                    ":shadowcolor=black:shadowx=1:shadowy=1")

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
