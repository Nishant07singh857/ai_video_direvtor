"""
MotionTrackingService — track objects/regions across video frames using FFmpeg.
Uses FFmpeg cropdetect + scene detection for basic motion analysis.
For advanced tracking, uses frame differencing via FFmpeg.
"""
import asyncio
import json
import logging
import re
import os
from typing import List, Dict, Any, Optional, Tuple

from app.core.config import settings

logger = logging.getLogger(__name__)


class MotionTrackingService:
    async def detect_motion_regions(self, file_path: str, sensitivity: float = 0.1) -> List[Dict[str, Any]]:
        """
        Detect motion regions using FFmpeg's select filter with scene change detection.
        Returns list of {time, motion_score} dicts.
        """
        threshold = max(0.01, min(1.0, sensitivity))
        cmd = [
            settings.FFMPEG_PATH or 'ffmpeg', '-i', file_path,
            '-vf', f'select=\'gt(scene,{threshold})\',showinfo',
            '-f', 'null', '-'
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        output = stderr.decode('utf-8', errors='replace')
        if proc.returncode != 0:
            raise RuntimeError(f"Motion detection failed (ffmpeg exit {proc.returncode}): {output[-300:]}")

        regions = []
        for line in output.splitlines():
            m = re.search(r'pts_time:([\d.]+)', line)
            if m:
                t = float(m.group(1))
                score_m = re.search(r'scene_score=([\d.]+)', line)
                score = float(score_m.group(1)) if score_m else threshold
                regions.append({'time': round(t, 3), 'motion_score': round(score, 4)})
        return regions

    async def track_crop_region(self, file_path: str, start_time: float = 0, duration: float = 5) -> Dict[str, Any]:
        """
        Use cropdetect to find the active content region of a video segment.
        Returns crop parameters {x, y, w, h, detected} or probes stream dimensions when full-frame.
        """
        cmd = [
            settings.FFMPEG_PATH or 'ffmpeg', '-ss', str(start_time), '-t', str(duration),
            '-i', file_path,
            '-vf', 'cropdetect=24:16:0',
            '-f', 'null', '-'
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        output = stderr.decode('utf-8', errors='replace')

        last_crop = None
        for line in output.splitlines():
            m = re.search(r'crop=(\d+):(\d+):(\d+):(\d+)', line)
            if m:
                last_crop = {
                    'w': int(m.group(1)),
                    'h': int(m.group(2)),
                    'x': int(m.group(3)),
                    'y': int(m.group(4)),
                    'detected': True,
                }
        if last_crop is not None:
            return last_crop
        if proc.returncode != 0:
            raise RuntimeError(f"Crop tracking failed (ffmpeg exit {proc.returncode}): {output[-300:]}")

        probe_cmd = [
            settings.FFPROBE_PATH or 'ffprobe', '-v', 'quiet', '-print_format', 'json',
            '-show_streams', '-select_streams', 'v:0', file_path,
        ]
        probe_proc = await asyncio.create_subprocess_exec(
            *probe_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        p_out, _ = await asyncio.wait_for(probe_proc.communicate(), timeout=30)
        try:
            streams = json.loads(p_out.decode('utf-8', errors='replace') or '{}').get('streams', [])
            if streams:
                return {
                    'w': int(streams[0].get('width') or 0),
                    'h': int(streams[0].get('height') or 0),
                    'x': 0,
                    'y': 0,
                    'detected': False,
                }
        except Exception:
            pass
        raise RuntimeError('Crop tracking failed: no crop region and stream probe returned no video dimensions')

    def build_stabilize_filter(self, shakiness: int = 5, accuracy: int = 15, smoothing: int = 10) -> Tuple[str, str]:
        """
        Build vidstabdetect + vidstabtransform filter pair.
        Returns (analysis_vf, transform_vf) — requires two-pass FFmpeg.
        """
        analysis = f'vidstabdetect=shakiness={shakiness}:accuracy={accuracy}:result=transforms.trf'
        transform = f'vidstabtransform=smoothing={smoothing}:input=transforms.trf:optalgo=gauss:crop=black'
        return analysis, transform

    async def analyze_motion_intensity(self, file_path: str) -> Dict[str, Any]:
        """
        Get overall motion intensity stats using mpdecimate filter.
        Returns {total_frames, static_frames, motion_ratio}.
        """
        cmd = [
            settings.FFMPEG_PATH or 'ffmpeg', '-i', file_path,
            '-vf', 'mpdecimate,metadata=print:file=-',
            '-f', 'null', '-'
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)

        # Count total frames from stderr
        full_output = stderr.decode('utf-8', errors='replace')
        total_frames = 0
        m = re.search(r'frame=\s*(\d+)', full_output)
        if m:
            total_frames = int(m.group(1))

        # Count decimated (static) frames from stdout metadata
        decimated_output = stdout.decode('utf-8', errors='replace') if stdout else ''
        static_count = decimated_output.count('lavfi.decimated')

        if proc.returncode != 0 or total_frames <= 0:
            raise RuntimeError(
                f"Motion intensity analysis failed (ffmpeg exit {proc.returncode}): {full_output[-300:]}"
            )

        motion_ratio = max(0.0, min(1.0, 1.0 - (static_count / total_frames)))

        return {
            'total_frames': total_frames,
            'static_frames': static_count,
            'motion_ratio': round(motion_ratio, 3),
            'classification': 'high_motion' if motion_ratio > 0.7 else ('medium_motion' if motion_ratio > 0.3 else 'low_motion'),
        }


_svc: Optional[MotionTrackingService] = None

def get_motion_tracking_service() -> MotionTrackingService:
    global _svc
    if _svc is None:
        _svc = MotionTrackingService()
    return _svc
