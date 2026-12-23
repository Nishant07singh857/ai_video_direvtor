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


async def run_batch_export_job(job_id) -> dict:
    """Execute one durable BatchExportJob (Celery or in-process fallback).

    Claims queued -> running atomically so a duplicate delivery cannot
    run the same batch twice; terminal state + per-preset results are
    written back to the row for ``GET /batch-export/jobs/{id}`` polling.
    """
    import uuid as _uuid

    from sqlalchemy import update

    from app.core import database
    from app.models.reliability import BatchExportJob

    jid = job_id if isinstance(job_id, _uuid.UUID) else _uuid.UUID(str(job_id))
    async with database.async_session_maker() as db:
        claim = await db.execute(
            update(BatchExportJob)
            .where(BatchExportJob.id == jid, BatchExportJob.status == "queued")
            .values(status="running")
        )
        await db.commit()
        if claim.rowcount != 1:
            return {"job_id": str(jid), "status": "not_queued"}
        job = await db.get(BatchExportJob, jid)
        assert job is not None  # claim above matched this row
        input_path, output_dir = str(job.input_path), str(job.output_dir)
        presets, base_name = list(job.presets or []), str(job.base_name)
    try:
        results = await get_batch_export_service().batch_export(
            input_path, output_dir, presets, base_name
        )
    except Exception as exc:
        logger.exception("Batch export job %s failed", jid)
        async with database.async_session_maker() as db:
            await db.execute(
                update(BatchExportJob)
                .where(BatchExportJob.id == jid)
                .values(status="failed", error=str(exc)[:2000])
            )
            await db.commit()
        raise
    async with database.async_session_maker() as db:
        await db.execute(
            update(BatchExportJob)
            .where(BatchExportJob.id == jid)
            .values(status="completed", results=results)
        )
        await db.commit()
    return {"job_id": str(jid), "status": "completed", "total": len(results)}
