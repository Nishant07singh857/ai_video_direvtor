"""
AudioMixerService — multi-track mixing, EQ, normalization, fade in/out.
All audio processing via FFmpeg filter_complex.
"""
import asyncio
import json
import logging
import re
from typing import Any, Dict

from app.core.config import settings

logger = logging.getLogger(__name__)


class AudioMixerService:
    async def normalize_loudness(self, file_path: str, target_lufs: float = -14.0) -> Dict[str, Any]:
        """
        Analyze loudness with FFmpeg loudnorm and return measured stats.
        Raises RuntimeError when FFmpeg fails or loudnorm JSON cannot be parsed.
        """
        cmd = [
            settings.FFMPEG_PATH or 'ffmpeg',
            '-i', file_path,
            '-af', f'loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json',
            '-f', 'null', '-',
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        output = stderr.decode('utf-8', errors='replace')
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg loudnorm failed: {output[-300:]}")
        json_match = re.search(r'\{[^{}]+\}', output, re.DOTALL)
        if not json_match:
            raise RuntimeError("FFmpeg loudnorm did not emit measurable loudness JSON")
        try:
            return json.loads(json_match.group())
        except Exception as exc:
            raise RuntimeError(f"Invalid FFmpeg loudnorm output: {exc}") from exc

    def build_eq_filter(self, bass: float = 0, mid: float = 0, treble: float = 0) -> str:
        """
        Build FFmpeg equalizer filter string.
        bass/mid/treble: gain in dB (-20 to +20)
        Returns: 'equalizer=f=100:t=o:w=200:g=2,equalizer=f=1000:t=o:w=500:g=0,...'
        """
        parts = []
        if abs(bass) > 0.01:
            parts.append(f'equalizer=f=100:t=o:w=200:g={bass:.1f}')
        if abs(mid) > 0.01:
            parts.append(f'equalizer=f=1000:t=o:w=500:g={mid:.1f}')
        if abs(treble) > 0.01:
            parts.append(f'equalizer=f=8000:t=o:w=3000:g={treble:.1f}')
        return ','.join(parts) if parts else 'anull'

    def build_fade_filter(self, fade_in: float = 0, fade_out: float = 0, duration: float = 0) -> str:
        """Build FFmpeg afade filter for in/out."""
        parts = []
        if fade_in > 0:
            parts.append(f'afade=t=in:st=0:d={fade_in}')
        if fade_out > 0 and duration > 0:
            start = max(0, duration - fade_out)
            parts.append(f'afade=t=out:st={start}:d={fade_out}')
        return ','.join(parts) if parts else 'anull'

    async def get_audio_stats(self, file_path: str) -> Dict[str, Any]:
        """Get audio stream properties via ffprobe."""
        cmd = [
            settings.FFPROBE_PATH or 'ffprobe',
            '-v', 'quiet', '-print_format', 'json',
            '-show_streams', '-select_streams', 'a', file_path,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f"ffprobe failed: {stderr.decode('utf-8', errors='replace')[-200:]}")
        data = json.loads(stdout.decode('utf-8', errors='replace') or '{}')
        streams = data.get('streams', [])
        if not streams:
            raise RuntimeError("No audio stream found in media file")
        s = streams[0]
        return {
            'duration': float(s.get('duration') or 0.0),
            'sample_rate': int(s.get('sample_rate') or 0),
            'channels': int(s.get('channels') or 0),
            'bit_rate': int(s.get('bit_rate') or 0),
        }

_svc = None
def get_audio_mixer_service() -> AudioMixerService:
    global _svc
    if _svc is None:
        _svc = AudioMixerService()
    return _svc
