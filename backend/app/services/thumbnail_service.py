"""
ThumbnailService — extract best frames + add text overlay for thumbnail generation.
"""
import asyncio, logging, os, uuid
from typing import List, Dict, Any
from pathlib import Path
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
            'ffmpeg', '-y', '-ss', str(timestamp), '-i', video_path,
            '-vframes', '1', '-vf', f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2',
            '-q:v', '2', output_path
        ]
        proc = await asyncio.create_subprocess_exec(*cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f'Frame extract failed: {stderr.decode()[-300:]}')
        return output_path

    async def find_best_frames(
        self,
        video_path: str,
        count: int = 5,
        output_dir: str = '/tmp/thumbnails',
    ) -> List[Dict[str, Any]]:
        """
        Find best thumbnail frames using FFmpeg select filter (scene score).
        Returns list of {timestamp, path, score}.
        """
        os.makedirs(output_dir, exist_ok=True)
        # Use scene detect to find high-impact frames
        out_pattern = os.path.join(output_dir, f'thumb_%03d.jpg')
        cmd = [
            'ffmpeg', '-y', '-i', video_path,
            '-vf', f"select='gt(scene,0.3)',scale=1280:720:force_original_aspect_ratio=decrease",
            '-vsync', 'vfr', '-q:v', '2', '-frames:v', str(count),
            out_pattern
        ]
        proc = await asyncio.create_subprocess_exec(*cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)

        frames = []
        for i in range(1, count + 1):
            path = os.path.join(output_dir, f'thumb_{i:03d}.jpg')
            if os.path.exists(path):
                frames.append({'index': i, 'path': path, 'exists': True})
        return frames

    async def add_text_overlay(
        self,
        image_path: str,
        output_path: str,
        title: str,
        subtitle: str = '',
        font_size: int = 72,
        font_color: str = 'white',
    ) -> str:
        """Add text title overlay to a thumbnail image using FFmpeg drawtext."""
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        safe_title = title.replace("'", "").replace(':', '').replace('"', '')
        safe_sub = subtitle.replace("'", "").replace(':', '').replace('"', '')

        filters = [
            # Dark gradient at bottom
            'drawbox=x=0:y=ih-200:w=iw:h=200:color=black@0.6:t=fill',
            # Title text
            f"drawtext=text='{safe_title}':fontsize={font_size}:fontcolor={font_color}:"
            f"x=(w-text_w)/2:y=h-180:shadowcolor=black:shadowx=2:shadowy=2",
        ]
        if safe_sub:
            filters.append(
                f"drawtext=text='{safe_sub}':fontsize={font_size//2}:fontcolor=yellow:"
                f"x=(w-text_w)/2:y=h-100:shadowcolor=black:shadowx=1:shadowy=1"
            )

        cmd = [
            'ffmpeg', '-y', '-i', image_path,
            '-vf', ','.join(filters),
            '-q:v', '2', output_path
        ]
        proc = await asyncio.create_subprocess_exec(*cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f'Thumbnail overlay failed: {stderr.decode()[-300:]}')
        return output_path

_svc = None
def get_thumbnail_service() -> ThumbnailService:
    global _svc
    if _svc is None:
        _svc = ThumbnailService()
    return _svc
