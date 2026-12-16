"""
SpeedRampService — apply speed changes and freeze frames using FFmpeg setpts/atempo.
"""
import asyncio, logging, os
from typing import Tuple

from app.core.config import settings

logger = logging.getLogger(__name__)

class SpeedRampService:
    def build_speed_filter(self, speed: float) -> Tuple[str, str]:
        """
        Build FFmpeg video + audio speed filters.
        speed=2.0 → 2x fast, speed=0.5 → half speed (slow mo)
        Returns: (video_filter, audio_filter)
        """
        speed = max(0.1, min(10.0, speed))  # clamp
        vf = f'setpts={1.0/speed:.4f}*PTS'
        # atempo accepts 0.5-2.0 only, chain for extremes
        if speed <= 0.5:
            af = f'atempo=0.5,atempo={speed*2:.4f}'
        elif speed >= 2.0:
            af = f'atempo=2.0,atempo={speed/2:.4f}'
        else:
            af = f'atempo={speed:.4f}'
        return vf, af

    def build_freeze_filter(self, freeze_start: float, freeze_duration: float) -> str:
        """
        Build a freeze frame filter using FFmpeg trim+setpts.
        Freezes at freeze_start for freeze_duration seconds, then resumes
        the original footage: [before][frozen][after]concat=n=3.
        """
        # [before][frozen][after]: the post-freeze portion must survive —
        # output duration = original duration + freeze_duration.
        # loop counts extra repeats of the single frozen frame; at a nominal
        # 25fps frame (0.04s) freeze_duration/0.04 repeats ~= freeze_duration.
        repeats = max(1, int(round(freeze_duration / 0.04)))
        return (
            f'split=3[body][freeze][tail]'
            f';[freeze]trim=start={freeze_start}:end={freeze_start+0.04},'
            f'setpts=PTS-STARTPTS,loop={repeats}:1,'
            f'setpts=PTS-STARTPTS,trim=duration={freeze_duration},'
            f'setpts=PTS-STARTPTS[frozen]'
            f';[body]trim=end={freeze_start},setpts=PTS-STARTPTS[before]'
            f';[tail]trim=start={freeze_start},setpts=PTS-STARTPTS[after]'
            f';[before][frozen][after]concat=n=3:v=1:a=0'
        )

    async def apply_speed_to_clip(
        self,
        input_path: str,
        output_path: str,
        speed: float,
    ) -> str:
        """
        Apply speed change to a clip. Returns output_path.
        Speed < 1.0 = slow motion, > 1.0 = fast forward.
        """
        vf, af = self.build_speed_filter(speed)
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        cmd = [
            settings.FFMPEG_PATH or 'ffmpeg', '-y', '-i', input_path,
            '-vf', vf, '-af', af,
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
            '-c:a', 'aac', output_path
        ]
        proc = await asyncio.create_subprocess_exec(*cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f'FFmpeg speed ramp failed: {stderr.decode()[-500:]}')
        return output_path

    async def apply_freeze_to_clip(self, input_path: str, output_path: str,
                                   freeze_start: float, freeze_duration: float) -> str:
        """Execute the freeze filter for real; output keeps post-freeze frames."""
        if freeze_start < 0 or freeze_duration <= 0:
            raise ValueError("freeze_start must be >= 0 and freeze_duration > 0")
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        cmd = [
            settings.FFMPEG_PATH or 'ffmpeg', '-y', '-i', input_path,
            '-filter_complex', f'[0:v]{self.build_freeze_filter(freeze_start, freeze_duration)}[vout]',
            '-map', '[vout]', '-map', '0:a?', '-c:v', 'libx264', '-preset', 'fast',
            '-crf', '23', '-c:a', 'aac', output_path,
        ]
        proc = await asyncio.create_subprocess_exec(*cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
        if proc.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError(f'FFmpeg freeze failed: {stderr.decode()[-500:]}')
        return output_path

_svc = None
def get_speed_ramp_service() -> SpeedRampService:
    global _svc
    if _svc is None:
        _svc = SpeedRampService()
    return _svc
