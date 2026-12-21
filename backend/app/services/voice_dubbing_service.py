"""
VoiceDubbingService — replace/overlay audio tracks in video.
Supports: mute original audio, replace with new audio track, mix original + new,
adjust volume levels, sync audio to video duration.
"""
import asyncio
import logging
import os
import uuid
from pathlib import Path
from typing import Dict, Any, Optional, Tuple

from app.core.config import settings

logger = logging.getLogger(__name__)


class VoiceDubbingService:
    def __init__(self, output_dir: Optional[str] = None):
        self._output_dir = Path(output_dir) if output_dir else (Path(settings.MEDIA_STORAGE_ROOT) / 'dubbed')
        self._output_dir.mkdir(parents=True, exist_ok=True)

    def _validated_output(self, output_path: Optional[str], prefix: str, ext: str) -> str:
        """Confine caller-supplied output paths to the dubbed output directory.

        Without this any authenticated user could make ffmpeg overwrite an
        arbitrary filesystem path (output_path was passed through verbatim).
        """
        if output_path is None:
            return str(self._output_dir / f'{prefix}_{uuid.uuid4().hex[:8]}.{ext}')
        candidate = Path(output_path)
        if not candidate.is_absolute():
            candidate = self._output_dir / candidate
        candidate = candidate.resolve()
        root = self._output_dir.resolve()
        if root != candidate and root not in candidate.parents:
            raise ValueError('output_path must be inside the dubbed output directory')
        candidate.parent.mkdir(parents=True, exist_ok=True)
        return str(candidate)

    async def replace_audio(
        self,
        video_path: str,
        audio_path: str,
        output_path: Optional[str] = None,
        keep_original_volume: float = 0.0,
        new_audio_volume: float = 1.0,
    ) -> str:
        """
        Replace video's audio with new audio track.
        keep_original_volume: 0.0 = full mute, 1.0 = keep original at full
        new_audio_volume: volume multiplier for new audio
        """
        output_path = self._validated_output(output_path, 'dubbed', 'mp4')

        ffmpeg_bin = settings.FFMPEG_PATH or 'ffmpeg'
        if keep_original_volume <= 0.01:
            # Full replacement: take video from input, audio from new file
            cmd = [
                ffmpeg_bin, '-y',
                '-i', video_path,
                '-i', audio_path,
                '-c:v', 'copy',
                '-map', '0:v:0', '-map', '1:a:0',
                '-af', f'volume={new_audio_volume}',
                '-shortest',
                output_path
            ]
        else:
            # Mix: blend original + new audio
            cmd = [
                ffmpeg_bin, '-y',
                '-i', video_path,
                '-i', audio_path,
                '-filter_complex',
                f'[0:a]volume={keep_original_volume}[orig];'
                f'[1:a]volume={new_audio_volume}[new];'
                f'[orig][new]amix=inputs=2:duration=first[out]',
                '-map', '0:v:0', '-map', '[out]',
                '-c:v', 'copy',
                output_path
            ]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f'Audio replacement failed: {stderr.decode()[-500:]}')
        return output_path

    async def extract_audio(self, video_path: str, output_path: Optional[str] = None) -> str:
        """Extract audio track from video as separate file."""
        output_path = self._validated_output(output_path, 'audio', 'wav')

        cmd = [settings.FFMPEG_PATH or 'ffmpeg', '-y', '-i', video_path, '-vn', '-acodec', 'pcm_s16le', '-ar', '44100', output_path]
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f'Audio extraction failed: {stderr.decode()[-500:]}')
        return output_path

    async def mute_video(self, video_path: str, output_path: Optional[str] = None) -> str:
        """Remove all audio from video."""
        output_path = self._validated_output(output_path, 'muted', 'mp4')

        cmd = [settings.FFMPEG_PATH or 'ffmpeg', '-y', '-i', video_path, '-an', '-c:v', 'copy', output_path]
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f'Muting failed: {stderr.decode()[-500:]}')
        return output_path

    def build_volume_filter(self, volume: float = 1.0) -> str:
        """Build FFmpeg volume adjustment filter."""
        return f'volume={max(0.0, min(5.0, volume))}'


_svc: Optional[VoiceDubbingService] = None
def get_voice_dubbing_service() -> VoiceDubbingService:
    global _svc
    if _svc is None:
        _svc = VoiceDubbingService()
    return _svc
