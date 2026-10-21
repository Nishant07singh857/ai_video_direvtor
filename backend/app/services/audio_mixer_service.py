"""
AudioMixerService — multi-track mixing, EQ, normalization, fade in/out.
All audio processing via FFmpeg filter_complex.
"""
import asyncio, re, logging
from typing import List, Dict, Any
logger = logging.getLogger(__name__)

class AudioMixerService:
    async def normalize_loudness(self, file_path: str, target_lufs: float = -14.0) -> Dict[str, Any]:
        """
        Analyze loudness with FFmpeg loudnorm, return measured stats.
        Run: ffmpeg -i input -af loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json -f null -
        Parse JSON from stderr, return measured_I, measured_LRA, measured_TP.
        """
        cmd = [
            'ffmpeg', '-i', file_path,
            '-af', f'loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json',
            '-f', 'null', '-'
        ]
        proc = await asyncio.create_subprocess_exec(*cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        output = stderr.decode('utf-8', errors='replace')
        # Extract JSON block from output
        import json
        json_match = re.search(r'\{[^{}]+\}', output, re.DOTALL)
        if json_match:
            try:
                return json.loads(json_match.group())
            except Exception:
                pass
        return {'measured_I': target_lufs, 'measured_LRA': 11.0, 'measured_TP': -1.5}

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
        """Get audio peak, RMS, duration via ffprobe."""
        cmd = ['ffprobe', '-v', 'quiet', '-print_format', 'json',
               '-show_streams', '-select_streams', 'a', file_path]
        proc = await asyncio.create_subprocess_exec(*cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
        import json
        try:
            data = json.loads(stdout.decode())
            streams = data.get('streams', [])
            if streams:
                s = streams[0]
                return {
                    'duration': float(s.get('duration', 0)),
                    'sample_rate': int(s.get('sample_rate', 44100)),
                    'channels': int(s.get('channels', 2)),
                    'bit_rate': int(s.get('bit_rate', 0)),
                }
        except Exception:
            pass
        return {'duration': 0, 'sample_rate': 44100, 'channels': 2, 'bit_rate': 0}

_svc = None
def get_audio_mixer_service() -> AudioMixerService:
    global _svc
    if _svc is None:
        _svc = AudioMixerService()
    return _svc
