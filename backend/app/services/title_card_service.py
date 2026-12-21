"""
TitleCardService — generates title cards and text overlays using FFmpeg drawtext.
Supports multiple styles, animations (fade in/out), backgrounds, and positioning.
"""
import asyncio
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Dict, Any, List, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

TITLE_STYLES = {
    "minimal": {
        "fontsize": 72, "fontcolor": "white", "bg_color": "black",
        "border": 0, "shadow": 0, "font": "Arial",
    },
    "cinematic": {
        "fontsize": 96, "fontcolor": "white", "bg_color": "black@0.7",
        "border": 3, "shadow": 2, "font": "Arial",
    },
    "bold": {
        "fontsize": 84, "fontcolor": "yellow", "bg_color": "black",
        "border": 4, "shadow": 3, "font": "Arial",
    },
    "lower_third": {
        "fontsize": 48, "fontcolor": "white", "bg_color": "0x222222@0.8",
        "border": 0, "shadow": 0, "font": "Arial",
    },
    "end_screen": {
        "fontsize": 64, "fontcolor": "white", "bg_color": "0x111111",
        "border": 2, "shadow": 1, "font": "Arial",
    },
    "subtitle_banner": {
        "fontsize": 36, "fontcolor": "white", "bg_color": "black@0.5",
        "border": 0, "shadow": 0, "font": "Arial",
    },
}


def _font_param() -> str:
    """Resolve a real font file cross-platform (was hardcoded C:/Windows/...,
    which made every title-card generation fail on Linux). Empty string lets
    ffmpeg fontconfig fall back when no file is found."""
    try:
        from video_engine.rendering.timeline_to_ffmpeg import TimelineCompiler

        font_path = TimelineCompiler._resolve_font_path("Arial")
        if font_path:
            return f":fontfile='{TimelineCompiler._escape_filter_path(font_path)}'"
    except Exception:
        pass
    return ""


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\").replace("'", "").replace('"', "")
        .replace(":", "\\:").replace("%", "\\%").replace(",", "\\,")
        .replace(";", "\\;").replace("[", "\\[").replace("]", "\\]")
    )


_XY_RE = re.compile(r"^[A-Za-z0-9_+\-*/(). ]+$")


class TitleCardService:
    def __init__(self, output_dir: Optional[str] = None):
        self._output_dir = Path(output_dir) if output_dir else Path(settings.MEDIA_STORAGE_ROOT) / "titles"
        self._output_dir.mkdir(parents=True, exist_ok=True)

    def build_drawtext_filter(
        self,
        text: str,
        style: str = "minimal",
        x: str = "(w-text_w)/2",
        y: str = "(h-text_h)/2",
        start_time: float = 0,
        duration: float = 5,
        fade_in: float = 0.5,
        fade_out: float = 0.5,
    ) -> str:
        """Build FFmpeg drawtext filter with animation."""
        if style not in TITLE_STYLES:
            raise ValueError(f"Unknown title card style '{style}'. Valid: {sorted(TITLE_STYLES)}")
        if not _XY_RE.match(x) or not _XY_RE.match(y):
            raise ValueError("x/y must be plain ffmpeg position expressions (no filter separators)")
        s = TITLE_STYLES[style]
        safe_text = _escape_drawtext(text)
        font_param = _font_param().lstrip(":")

        parts = [
            f"drawtext=text='{safe_text}'",
        ]
        if font_param:
            parts.append(font_param)
        parts += [
            f"fontsize={s['fontsize']}",
            f"fontcolor={s['fontcolor']}",
            f"x={x}",
            f"y={y}",
            f"borderw={s['border']}",
            f"shadowx={s['shadow']}",
            f"shadowy={s['shadow']}",
            f"enable='between(t,{start_time},{start_time + duration})'",
        ]
        if fade_in > 0 or fade_out > 0:
            end = start_time + duration
            alpha = (
                f"alpha='if(lt(t,{start_time + fade_in}),(t-{start_time})/{fade_in or 0.001},"
                f"if(gt(t,{end - fade_out}),({end}-t)/{fade_out or 0.001},1))'"
            )
            parts.append(alpha)
        
        # Add box background
        if s.get('bg_color') and s['bg_color'] != 'none':
            parts.append(f"box=1")
            parts.append(f"boxcolor={s['bg_color']}")
            parts.append("boxborderw=10")
        
        return ':'.join(parts)

    async def generate_title_card(
        self,
        text: str,
        style: str = "minimal",
        width: int = 1920,
        height: int = 1080,
        duration: float = 5,
        output_path: Optional[str] = None,
    ) -> str:
        """Generate a standalone title card video using FFmpeg."""
        if output_path is None:
            output_path = str(self._output_dir / f"title_{uuid.uuid4().hex[:8]}.mp4")
        
        if style not in TITLE_STYLES:
            raise ValueError(f"Unknown title card style '{style}'. Valid: {sorted(TITLE_STYLES)}")
        # Confine caller output paths to the titles directory.
        candidate = Path(output_path).resolve()
        root = self._output_dir.resolve()
        if root != candidate and root not in candidate.parents:
            raise ValueError('output_path must be inside the titles output directory')
        output_path = str(candidate)
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        s = TITLE_STYLES[style]
        safe_text = _escape_drawtext(text)

        vf = (
            f"drawtext=text='{safe_text}'"
            f"{_font_param()}"
            f":fontsize={s['fontsize']}"
            f":fontcolor={s['fontcolor']}"
            f":x=(w-text_w)/2:y=(h-text_h)/2"
            f":borderw={s['border']}"
        )

        cmd = [
            'ffmpeg', '-y',
            '-f', 'lavfi', '-i', f'color=c=black:s={width}x{height}:d={duration}:r=30',
            '-f', 'lavfi', '-i', f'anullsrc=r=44100:cl=stereo',
            '-t', str(duration),
            '-vf', vf,
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
            '-c:a', 'aac', '-shortest',
            output_path
        ]
        
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f"Title card generation failed: {stderr.decode(errors='replace')[-500:]}")
        
        return output_path

    def list_styles(self) -> List[Dict[str, Any]]:
        return [{"name": k, **v} for k, v in TITLE_STYLES.items()]


_svc: Optional[TitleCardService] = None

def get_title_card_service() -> TitleCardService:
    global _svc
    if _svc is None:
        _svc = TitleCardService()
    return _svc
