"""
SmartCutService — detects silence and motion events in a video using FFmpeg.
Returns cut suggestions based on silence gaps and motion changes.
"""
import asyncio
import json
import logging
import re
from pathlib import Path
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)


class SmartCutService:
    async def detect_silence(
        self,
        file_path: str,
        noise_db: float = -40.0,
        min_duration: float = 0.5,
    ) -> List[Dict[str, float]]:
        """
        Run FFmpeg silencedetect filter. Returns list of {start, end, duration} dicts.
        Example: [{"start": 2.3, "end": 3.8, "duration": 1.5}, ...]
        """
        cmd = [
            "ffmpeg", "-i", file_path,
            "-af", f"silencedetect=noise={noise_db}dB:d={min_duration}",
            "-f", "null", "-",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        output = stderr.decode("utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(
                f"Silence detection failed (ffmpeg exit {proc.returncode}): {output[-300:]}"
            )

        silences = []
        start = None
        for line in output.splitlines():
            m_start = re.search(r"silence_start: ([\d.]+)", line)
            m_end = re.search(r"silence_end: ([\d.]+)", line)
            if m_start:
                start = float(m_start.group(1))
            if m_end and start is not None:
                end = float(m_end.group(1))
                silences.append({"start": start, "end": end, "duration": round(end - start, 3)})
                start = None
        return silences

    async def detect_scene_changes(
        self,
        file_path: str,
        threshold: float = 0.3,
    ) -> List[Dict[str, Any]]:
        """
        Run FFmpeg scdet filter to detect scene changes.
        Returns list of {time, score} dicts.
        """
        cmd = [
            "ffmpeg", "-i", file_path,
            "-vf", f"scdet=threshold={threshold}",
            "-f", "null", "-",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        output = stderr.decode("utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(
                f"Scene detection failed (ffmpeg exit {proc.returncode}): {output[-300:]}"
            )

        scenes = []
        for line in output.splitlines():
            m = re.search(r"lavfi\.scd\.time=(\S+).*lavfi\.scd\.score=(\S+)", line)
            if not m:
                m = re.search(r"pts_time:(\S+).*score:(\S+)", line)
            if m:
                try:
                    scenes.append({"time": float(m.group(1)), "score": float(m.group(2))})
                except ValueError:
                    pass
        return scenes

    async def suggest_cuts(
        self,
        file_path: str,
        noise_db: float = -40.0,
        silence_min_duration: float = 0.5,
        scene_threshold: float = 0.3,
    ) -> Dict[str, Any]:
        """Combined: detect silence + scene changes, return suggested cut points."""
        silences, scenes = await asyncio.gather(
            self.detect_silence(file_path, noise_db, silence_min_duration),
            self.detect_scene_changes(file_path, scene_threshold),
        )
        # Cut suggestions: start of silence gaps + scene change times
        cut_times = sorted(set(
            [s["start"] for s in silences] +
            [s["time"] for s in scenes]
        ))
        return {
            "file_path": file_path,
            "silence_regions": silences,
            "scene_changes": scenes,
            "suggested_cut_times": cut_times,
        }


_service: Optional[SmartCutService] = None

def get_smart_cut_service() -> SmartCutService:
    global _service
    if _service is None:
        _service = SmartCutService()
    return _service
