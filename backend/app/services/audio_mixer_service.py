"""
AudioMixerService — multi-track mixing, EQ, normalization, fade in/out.
All audio processing via real FFmpeg filter_complex execution:
mix_tracks() renders amix+volume+pan+EQ+fade to a file, get_audio_stats()
measures peak/RMS with volumedetect, normalize_loudness_file() does a real
two-pass loudnorm. The build_* helpers only build the filter strings those
executors (and the timeline compiler, same semantics) run.
"""
import asyncio
import json
import logging
import math
import os
import re
from typing import Any, Dict, List, Optional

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

    async def measure_levels(self, file_path: str) -> Dict[str, float]:
        """Measure real peak/RMS (dBFS) with FFmpeg volumedetect."""
        cmd = [settings.FFMPEG_PATH or 'ffmpeg', '-i', file_path,
               '-af', 'volumedetect', '-f', 'null', '-']
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        output = stderr.decode('utf-8', errors='replace')
        mean = re.search(r'mean_volume:\s*(-?[\d.]+) dB', output)
        peak = re.search(r'max_volume:\s*(-?[\d.]+) dB', output)
        if proc.returncode != 0 or not mean or not peak:
            raise RuntimeError(f"FFmpeg volumedetect failed: {output[-300:]}")
        rms_db, peak_db = float(mean.group(1)), float(peak.group(1))
        return {
            'rms_db': rms_db,
            'peak_db': peak_db,
            'rms_linear': 10 ** (rms_db / 20.0),
            'peak_linear': 10 ** (peak_db / 20.0),
        }

    async def get_audio_stats(self, file_path: str) -> Dict[str, Any]:
        """Stream properties via ffprobe plus measured peak/RMS levels."""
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
        levels = await self.measure_levels(file_path)
        return {
            'duration': float(s.get('duration') or 0.0),
            'sample_rate': int(s.get('sample_rate') or 0),
            'channels': int(s.get('channels') or 0),
            'bit_rate': int(s.get('bit_rate') or 0),
            **levels,
        }

    async def mix_tracks(
        self,
        tracks: List[Dict[str, Any]],
        output_path: str,
        master_volume: float = 1.0,
        master_muted: bool = False,
    ) -> Dict[str, Any]:
        """Render a real multi-track mix with FFmpeg amix.

        Each track: {path, volume=1.0, pan=-1..1, muted, solo,
        eq={bass,mid,treble}, fade_in, fade_out, duration}.
        Solo semantics: if any track is solo, non-solo tracks are silent.
        Track volume x master volume is the applied gain, so changing
        either measurably changes output RMS. Returns measured levels.
        """
        if not tracks:
            raise ValueError("mix_tracks requires at least one track")
        if not math.isfinite(master_volume) or master_volume < 0:
            raise ValueError("master_volume must be finite and >= 0")
        solo_active = any(t.get('solo') for t in tracks)
        cmd: List[str] = [settings.FFMPEG_PATH or 'ffmpeg', '-y']
        for track in tracks:
            if not os.path.isfile(str(track.get('path') or '')):
                raise ValueError(f"Track file not found: {track.get('path')}")
            cmd += ['-i', str(track['path'])]
        parts, labels = [], []
        for i, track in enumerate(tracks):
            volume = float(track.get('volume', 1.0))
            if not math.isfinite(volume) or volume < 0:
                raise ValueError(f"Track {i} volume must be finite and >= 0")
            if track.get('muted') or (solo_active and not track.get('solo')) or master_muted:
                volume = 0.0
            gain = volume * master_volume
            chain = [f'volume={gain:g}']
            eq = track.get('eq') or {}
            eq_filter = self.build_eq_filter(float(eq.get('bass', 0) or 0),
                                             float(eq.get('mid', 0) or 0),
                                             float(eq.get('treble', 0) or 0))
            if eq_filter != 'anull':
                chain.append(eq_filter)
            fade_filter = self.build_fade_filter(float(track.get('fade_in', 0) or 0),
                                                 float(track.get('fade_out', 0) or 0),
                                                 float(track.get('duration', 0) or 0))
            if fade_filter != 'anull':
                chain.append(fade_filter)
            chain.append('aresample=48000')
            chain.append('aformat=channel_layouts=stereo:sample_fmts=fltp')
            pan = max(-1.0, min(1.0, float(track.get('pan', 0) or 0)))
            if abs(pan) > 1e-6:
                left = 1.0 if pan <= 0 else 1.0 - pan
                right = 1.0 if pan >= 0 else 1.0 + pan
                chain.append(f'pan=stereo|c0={left:g}*c0|c1={right:g}*c1')
            parts.append(f"[{i}:a]{','.join(chain)}[t{i}]")
            labels.append(f'[t{i}]')
        if len(labels) == 1:
            parts.append(f'{labels[0]}acopy[mix]')
        else:
            parts.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest"
                         f':dropout_transition=0:normalize=0[mix]')
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        cmd += ['-filter_complex', ';'.join(parts), '-map', '[mix]',
                '-c:a', 'aac', '-b:a', '128k', output_path]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f"FFmpeg mix failed: {stderr.decode(errors='replace')[-500:]}")
        return {'output_path': output_path, **await self.measure_levels(output_path)}

    async def normalize_loudness_file(
        self, input_path: str, output_path: str, target_lufs: float = -14.0,
    ) -> Dict[str, Any]:
        """Two-pass loudnorm: measure, then render with measured values."""
        measured = await self.normalize_loudness(input_path, target_lufs)
        loudnorm = (
            f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11"
            f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
            f":offset={measured['target_offset']}:linear=true"
        )
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        cmd = [settings.FFMPEG_PATH or 'ffmpeg', '-y', '-i', input_path,
               '-af', loudnorm, '-c:a', 'aac', '-b:a', '128k', output_path]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f"FFmpeg loudnorm render failed: {stderr.decode(errors='replace')[-500:]}")
        return {'output_path': output_path, 'measured': measured,
                **await self.measure_levels(output_path)}

_svc = None
def get_audio_mixer_service() -> AudioMixerService:
    global _svc
    if _svc is None:
        _svc = AudioMixerService()
    return _svc
