"""
TitleCardService — generates title cards and text overlays using FFmpeg drawtext.
Supports multiple styles, animations (fade in/out), backgrounds, and positioning.
"""
import asyncio
import logging
import os
import uuid
from pathlib import Path
from typing import Dict, Any, List, Optional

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


class TitleCardService:
    def __init__(self, output_dir: str = "media_storage/titles"):
        self._output_dir = Path(output_dir)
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
        s = TITLE_STYLES.get(style, TITLE_STYLES["minimal"])
        safe_text = text.replace("'", "").replace('"', '').replace(':', '\\:')
        
        # Windows font path fallback
        font_path = 'C\\:/Windows/Fonts/arial.ttf'
        
        parts = [
            f"drawtext=text='{safe_text}'",
            f"fontfile='{font_path}'",
            f"fontsize={s['fontsize']}",
            f"fontcolor={s['fontcolor']}",
            f"x={x}",
            f"y={y}",
            f"borderw={s['border']}",
            f"shadowx={s['shadow']}",
            f"shadowy={s['shadow']}",
            f"enable='between(t,{start_time},{start_time + duration})'",
        ]
        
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
        
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        s = TITLE_STYLES.get(style, TITLE_STYLES["minimal"])
        bg = s.get('bg_color', 'black').split('@')[0]  # Remove alpha for color source
        safe_text = text.replace("'", "").replace('"', '').replace(':', '\\:')
        font_path = 'C\\:/Windows/Fonts/arial.ttf'

        vf = (
            f"drawtext=text='{safe_text}'"
            f":fontfile='{font_path}'"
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
        if proc.returncode != 0:
            raise RuntimeError(f"Title card generation failed: {stderr.decode()[-500:]}")
        
        return output_path

    def list_styles(self) -> List[Dict[str, Any]]:
        return [{"name": k, **v} for k, v in TITLE_STYLES.items()]


_svc: Optional[TitleCardService] = None

def get_title_card_service() -> TitleCardService:
    global _svc
    if _svc is None:
        _svc = TitleCardService()
    return _svc
