"""AI Provider Abstraction (Phase 29): Configured LLM/Vision/Audio adapters."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Optional

from PIL import Image, ImageStat

from app.core.config import settings


class AIProvider(ABC):
    @abstractmethod
    async def generate_text(self, prompt: str, **kwargs) -> str:
        """Generates text from a given prompt."""
        ...

    @abstractmethod
    async def analyze_vision(
        self, image_url_or_path: str, prompt: str, **kwargs
    ) -> str:
        """Analyzes an image and returns a text result based on the prompt."""
        ...

    @abstractmethod
    async def process_audio(self, audio_url_or_path: str, **kwargs) -> Dict[str, Any]:
        """Processes audio (e.g., transcription) and returns structured data."""
        ...


class ConfiguredAIProvider(AIProvider):
    """Unified provider routing to configured LLM APIs or deterministic local engines."""

    def get_capabilities(self) -> Dict[str, Any]:
        llm_ready = bool(settings.LLM_ENABLED and settings.LLM_API_URL)
        return {
            "provider": "openai_compatible" if llm_ready else "local_deterministic",
            "llm_enabled": bool(settings.LLM_ENABLED),
            "endpoint_configured": bool(settings.LLM_API_URL),
            "model": settings.LLM_MODEL or "default-local",
            "vision_engine": "pillow_histogram",
            "audio_probe": "ffprobe" if shutil.which("ffprobe") else "unavailable",
            # This provider probes audio metadata only; it does not transcribe.
            "transcription": "unavailable",
        }

    async def generate_text(self, prompt: str, **kwargs) -> str:
        clean = (prompt or "").strip()
        if not clean:
            raise RuntimeError("prompt must not be empty")
        if settings.LLM_ENABLED and settings.LLM_API_URL:
            from app.services.swarm_orchestrator import BaseVideoAgent
            resp = await BaseVideoAgent().call_llm(clean)
            if isinstance(resp, str):
                return resp
            return json.dumps(resp)

        raise RuntimeError(
            "Text generation requires a configured LLM (set LLM_ENABLED=true and LLM_API_URL)"
        )

    async def analyze_vision(
        self, image_url_or_path: str, prompt: str, **kwargs
    ) -> str:
        target = (image_url_or_path or "").strip()
        if target and Path(target).is_file():
            try:
                with Image.open(target) as raw:
                    rgb = raw.convert("RGB")
                    stat = ImageStat.Stat(rgb)
                    mean_luma = round(
                        (0.299 * stat.mean[0] + 0.587 * stat.mean[1] + 0.114 * stat.mean[2]),
                        1,
                    )
                    w, h = rgb.size
                    exposure = (
                        "underexposed" if mean_luma < 65 else "overexposed" if mean_luma > 205 else "balanced"
                    )
                    aspect = round(w / max(1, h), 2)
                    return json.dumps(
                        {
                            "width": w,
                            "height": h,
                            "aspect_ratio": aspect,
                            "mean_luminance": mean_luma,
                            "exposure_assessment": exposure,
                            "rgb_means": [round(v, 1) for v in stat.mean[:3]],
                            "prompt_context": prompt[:120],
                        }
                    )
            except Exception as exc:
                return f"Local image analysis failed: {exc}"

        return json.dumps(
            {
                "status": "deferred",
                "reason": "Local file not found or remote VLM disabled",
                "target": target[:120],
                "prompt_context": prompt[:120],
            }
        )

    async def process_audio(self, audio_url_or_path: str, **kwargs) -> Dict[str, Any]:
        target = (audio_url_or_path or "").strip()
        if not target or not Path(target).is_file():
            return {
                "status": "unavailable",
                "duration_seconds": None,
                "sample_rate": None,
                "channels": None,
                "transcript": None,
                "transcription_status": "unavailable",
                "transcription_error": (
                    "transcription_unavailable: audio file not found and no "
                    "speech-to-text engine is wired into this provider"
                ),
            }

        duration: Optional[float] = None
        sample_rate: Optional[int] = None
        channels: Optional[int] = None
        ffprobe = shutil.which("ffprobe")
        if ffprobe:
            try:
                proc = subprocess.run(
                    [
                        ffprobe,
                        "-v",
                        "quiet",
                        "-print_format",
                        "json",
                        "-show_format",
                        "-show_streams",
                        target,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc.returncode == 0:
                    meta = json.loads(proc.stdout or "{}")
                    fmt = meta.get("format") or {}
                    if fmt.get("duration"):
                        duration = round(float(fmt["duration"]), 3)
                    for st in meta.get("streams") or []:
                        if st.get("codec_type") == "audio":
                            sample_rate = int(st.get("sample_rate") or 0) or None
                            channels = int(st.get("channels") or 0) or None
                            break
            except Exception:
                pass

        return {
            "status": "probed",
            "file": Path(target).name,
            "file_size": os.path.getsize(target),
            "duration_seconds": duration,
            "sample_rate": sample_rate,
            "channels": channels,
            # ffprobe metadata only -- never present an empty string as a transcript.
            "transcript": None,
            "transcription_status": "unavailable",
            "transcription_error": (
                "transcription_unavailable: no speech-to-text engine is wired "
                "into this provider; audio metadata probe only"
            ),
        }
