"""
BatchExportService — export one timeline to multiple formats simultaneously.
"""
import asyncio, logging, os, uuid, json
from typing import List, Dict, Any
from pathlib import Path
logger = logging.getLogger(__name__)

PRESET_ARGS = {
    'youtube_1080p':   ['-vf', 'scale=1920:1080', '-c:v', 'libx264', '-crf', '18', '-preset', 'fast', '-c:a', 'aac', '-b:a', '192k'],
    'instagram_reels': ['-vf', 'scale=1080:1920', '-c:v', 'libx264', '-crf', '20', '-preset', 'fast', '-c:a', 'aac', '-b:a', '128k'],
    'tiktok':          ['-vf', 'scale=1080:1920', '-c:v', 'libx264', '-crf', '22', '-preset', 'fast', '-c:a', 'aac', '-b:a', '128k'],
    'twitter':         ['-vf', 'scale=1280:720',  '-c:v', 'libx264', '-crf', '23', '-preset', 'fast', '-c:a', 'aac', '-b:a', '128k'],
    'podcast_audio':   ['-vn', '-c:a', 'libmp3lame', '-b:a', '192k'],
}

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
        args = PRESET_ARGS.get(preset, PRESET_ARGS['youtube_1080p'])
        cmd = ['ffmpeg', '-y', '-i', input_path] + args + [output_path]
        proc = await asyncio.create_subprocess_exec(*cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=600)
            success = proc.returncode == 0
            return {
                'preset': preset,
                'output_path': output_path,
                'success': success,
                'error': None if success else stderr.decode(errors='replace')[-300:],
            }
        except asyncio.TimeoutError:
            proc.kill()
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
