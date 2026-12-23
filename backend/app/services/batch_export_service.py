"""
BatchExportService — export one timeline to multiple formats simultaneously.
"""
import asyncio, logging, os
from typing import List, Dict, Any

from app.core.config import settings
from app.services.export_presets_service import PRESET_FFMPEG_ARGS as PRESET_ARGS, get_ffmpeg_args_for_preset

logger = logging.getLogger(__name__)


def _ffmpeg_concurrency() -> int:
    # Settings value 0 = auto (previous env semantics): cap at 4 / cpu_count.
    return settings.BATCH_EXPORT_FFMPEG_CONCURRENCY or max(
        1, min(4, os.cpu_count() or 2)
    )


# Process-wide cap: concurrent batch requests share this, so N requests x
# M presets can no longer spawn N*M simultaneous ffmpeg processes.
_FFMPEG_SEMAPHORE = asyncio.Semaphore(_ffmpeg_concurrency())

EXT_MAP = {
    'podcast_audio': '.mp3',
}

class BatchExportService:
    async def export_single(
        self,
        input_path: str,
        output_path: str,
        preset: str,
    ) -> Dict[str, Any]:
        """Run FFmpeg for one preset. Returns result dict."""
        args = get_ffmpeg_args_for_preset(preset)
        ffmpeg_bin = settings.FFMPEG_PATH or 'ffmpeg'
        cmd = [ffmpeg_bin, '-y', '-i', input_path] + args + [output_path]
        async with _FFMPEG_SEMAPHORE:
            proc = await asyncio.create_subprocess_exec(*cmd,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                _, stderr = await asyncio.wait_for(proc.communicate(), timeout=600)
                file_ok = os.path.isfile(output_path) and os.path.getsize(output_path) > 0
                success = proc.returncode == 0 and file_ok
                return {
                    'preset': preset,
                    'output_path': output_path,
                    'success': success,
                    'error': None if success else (stderr.decode(errors='replace')[-300:] or 'Empty output file'),
                }
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return {'preset': preset, 'output_path': output_path, 'success': False, 'error': 'Timeout'}

    async def batch_export(
        self,
        input_path: str,
        output_dir: str,
        presets: List[str],
        base_name: str = 'export',
    ) -> List[Dict[str, Any]]:
        """
        Export input_path to all requested presets concurrently.
        Returns list of result dicts, one per preset.
        """
        os.makedirs(output_dir, exist_ok=True)
        tasks = []
        for preset in presets:
            ext = EXT_MAP.get(preset, '.mp4')
            out = os.path.join(output_dir, f'{base_name}_{preset}{ext}')
            tasks.append(self.export_single(input_path, out, preset))
        results = await asyncio.gather(*tasks, return_exceptions=False)
        return list(results)

_svc = None
def get_batch_export_service() -> BatchExportService:
    global _svc
    if _svc is None:
        _svc = BatchExportService()
    return _svc
