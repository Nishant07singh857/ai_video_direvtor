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
    """Escape for drawtext with expansion=none (quotes preserved --
    stripping them silently changed the user's title, audit P2-9)."""
    return (
        text.replace("\\", "\\\\").replace("'", "'\\\\\\''")
        .replace(":", "\\:").replace(",", "\\,")
        .replace(";", "\\;").replace("[", "\\[").replace("]", "\\]")
    )


def _wrapped_drawtexts(text: str, width: int, fontsize: int,
                       fontcolor: str, y_center: str,
                       extra: str = "") -> list[str]:
    """One drawtext per wrapped line; long titles shrink/wrap instead
    of running off-frame (audit P2-9)."""
    from video_engine.rendering.timeline_to_ffmpeg import wrap_text_for_frame

    lines, fitted = wrap_text_for_frame(text, width, fontsize)
    if not lines:
        lines, fitted = [text], fontsize
    line_h = fitted * 1.22
    out = []
    for li, line in enumerate(lines):
        offset = (li - (len(lines) - 1) / 2) * line_h
        out.append(
            f"drawtext=text='{_escape_drawtext(line)}':expansion=none"
            f"{_font_param()}:fontsize={fitted}:fontcolor={fontcolor}"
            f":x=(w-text_w)/2:y=({y_center})+{offset:g}{extra}")
    return out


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
        if not (duration > 0) or start_time < 0 or fade_in < 0 or fade_out < 0:
            raise ValueError("title timing must satisfy start>=0, duration>0, fades>=0")
        extra = (
            f":borderw={s['border']}:shadowx={s['shadow']}"
            f":shadowy={s['shadow']}"
            f":enable='between(t,{start_time:g},{start_time + duration:g})'")
        if fade_in > 0 or fade_out > 0:
            end = start_time + duration
            extra += (
                f":alpha='if(lt(t,{start_time + fade_in:g}),"
                f"(t-{start_time:g})/{fade_in or 0.001:g},"
                f"if(gt(t,{end - fade_out:g}),({end:g}-t)/"
                f"{fade_out or 0.001:g},1))'")
        if s.get("bg_color") and s["bg_color"] != "none":
            extra += f":box=1:boxcolor={s['bg_color']}:boxborderw=10"
        # y expression is the centre; wrapped lines stack around it.
        y_center = y.replace("text_h", "0").replace("th", "0")
        parts = _wrapped_drawtexts(text, 1920, int(s["fontsize"]),
                                   str(s["fontcolor"]), y_center, extra)
        # Caller x expression: wrapped helper centres; honour a plain
        # numeric x by substituting it.
        if x.replace(".", "").replace("-", "").isdigit():
            parts = [part.replace("x=(w-text_w)/2", f"x={x}") for part in parts]
        return ','.join(parts)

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
        if width < 2 or height < 2 or width % 2 or height % 2 or duration <= 0:
            raise ValueError("title card width/height must be even and "
                             "duration positive")
        vf = ",".join(_wrapped_drawtexts(
            text, width, int(s["fontsize"]), str(s["fontcolor"]),
            "(h)/2", f":borderw={s['border']}"))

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
