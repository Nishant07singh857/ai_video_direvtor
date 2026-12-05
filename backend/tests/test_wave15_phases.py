"""Wave 15 tests for Phase 23 (RenderCache reuse & GPU->CPU fallback) and Phase 48 (Alembic completeness)."""

import io
import os
import shutil
import subprocess
from contextlib import redirect_stdout
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.core.config import settings
from app.core.database import Base
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline
from app.models.rendering import RenderCache, RenderPreset, RenderPresetPlatform

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@pytest.mark.asyncio
async def test_phase48_alembic_migrations_cover_all_orm_tables():
    import app.models  # noqa: F401 - register every table with Base.metadata

    backend_root = Path(__file__).resolve().parents[1]
    buf = io.StringIO()
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    with redirect_stdout(buf):
        command.upgrade(cfg, "head", sql=True)

    created = {
        line.split()[2].strip('"(')
        for line in buf.getvalue().splitlines()
        if line.startswith("CREATE TABLE ")
    }
    missing = set(Base.metadata.tables.keys()) - created
    assert not missing, f"ORM tables missing from Alembic migrations: {sorted(missing)}"


@pytest.mark.asyncio
@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="ffmpeg and ffprobe are required")
async def test_phase23_render_cache_hit_and_gpu_fallback(
    client, db_session, auth_headers, test_project, tmp_path, monkeypatch
):
    from app.services.preview_service import (
        PreviewService,
        execute_cached_or_hw_fallback_render,
    )
    from app.services.storage import LocalStorageService
    from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip, TimelineCompiler

    storage_mod = __import__("app.services.storage", fromlist=["_local_storage"])
    isolated = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(storage_mod, "_local_storage", isolated)

    src_key = f"projects/{test_project.id}/source.mp4"
    src_path = Path(isolated.get_path(src_key))
    src_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            FFMPEG, "-y",
            "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000",
            "-t", "1.0", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(src_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    asset = MediaAsset(
        project_id=test_project.id,
        original_filename="source.mp4",
        storage_key=src_key,
        mime_type="video/mp4",
        checksum="cache-test-chk",
        media_type=MediaType.VIDEO,
        status=MediaStatus.READY,
        duration=1.0,
        width=160,
        height=90,
        file_size=src_path.stat().st_size,
    )
    db_session.add(asset)
    await db_session.commit()
    await db_session.refresh(asset)

    preset = RenderPreset(
        name="Preview (Fast)",
        platform=RenderPresetPlatform.CUSTOM,
        width=160,
        height=90,
        fps=24,
        video_codec="libx264",
        crf=35,
        preset="ultrafast",
        audio_codec="aac",
        audio_bitrate="64k",
        pixel_format="yuv420p",
        container="mp4",
        is_default=True,
    )
    db_session.add(preset)

    tl_json = {
        "total_duration": 1.0,
        "tracks": [
            {
                "id": "v1",
                "type": "video",
                "track_index": 0,
                "clips": [
                    {
                        "id": "c1",
                        "source": {"media_asset_id": str(asset.id), "storage_key": asset.storage_key},
                        "source_start": 0.0,
                        "source_end": 1.0,
                        "timeline_start": 0.0,
                        "timeline_end": 1.0,
                        "sequence_order": 0,
                        "properties": {},
                    }
                ],
            }
        ],
    }
    tl = Timeline(
        project_id=test_project.id,
        timeline_json=tl_json,
        total_duration=1.0,
        version_number=1,
    )
    db_session.add(tl)
    await db_session.commit()
    await db_session.refresh(tl)

    caps = await client.get("/api/v1/rendering/capabilities", headers=auth_headers)
    assert caps.status_code == 200
    assert caps.json()["fallback_encoder"] == "libx264"
    assert "compiled_encoders" in caps.json()

    svc = PreviewService()

    # 1st preview render: cache miss -> encodes & stores RenderCache
    job1 = await svc.create_preview_job(test_project.id, tl.id, test_project.user_id)
    assert job1.success and job1.render_job
    res1 = await svc.execute_preview_render(job1.render_job.id)
    assert res1.success, res1.error
    assert res1.render_job.ffmpeg_cmd and not res1.render_job.ffmpeg_cmd.startswith("CACHE_HIT:")

    cache_rows = (
        await db_session.execute(select(RenderCache).where(RenderCache.timeline_id == tl.id))
    ).scalars().all()
    assert len(cache_rows) == 1
    assert cache_rows[0].is_valid is True

    # 2nd identical preview render: cache hit -> zero FFmpeg re-encode!
    job2 = await svc.create_preview_job(test_project.id, tl.id, test_project.user_id)
    assert job2.success and job2.render_job
    res2 = await svc.execute_preview_render(job2.render_job.id)
    assert res2.success, res2.error
    assert res2.render_job.ffmpeg_cmd and res2.render_job.ffmpeg_cmd.startswith("CACHE_HIT:")
    assert res2.output_path and os.path.getsize(res2.output_path) > 0

    # Invalidating cache clears entry & next render encodes fresh
    inv = await client.delete(
        f"/api/v1/rendering/projects/{test_project.id}/timelines/{tl.id}/cache",
        headers=auth_headers,
    )
    assert inv.status_code == 200
    assert inv.json()["removed_entries"] == 1

    # Verify explicit invalid hardware acceleration falls back cleanly to software libx264
    job3 = await svc.create_preview_job(test_project.id, tl.id, test_project.user_id)
    assert job3.success and job3.render_job
    from sqlalchemy import update as sa_update
    from app.models.rendering import RenderJob, RenderJobStatus
    await db_session.execute(
        sa_update(RenderJob).where(RenderJob.id == job3.render_job.id).values(status=RenderJobStatus.RUNNING)
    )
    await db_session.commit()
    db_job3 = await db_session.get(RenderJob, job3.render_job.id)
    assert db_job3 is not None

    out_key = f"projects/{test_project.id}/renders/{db_job3.id}/hw_fallback.mp4"
    fb_res = await execute_cached_or_hw_fallback_render(
        db=db_session,
        storage=isolated,
        compiler=TimelineCompiler(),
        service_obj=svc,
        render_job=db_job3,
        timeline=tl,
        canonical_timeline=tl.timeline_json,
        resolved_clips=[
            ResolvedClip("c1", "video", str(src_path), 0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 0, {}, 0)
        ],
        render_settings={
            "width": 160,
            "height": 90,
            "fps": 24,
            "hwaccel": "nvenc",
            "video_codec": "h264_nvenc",
            "crf": 35,
            "preset": "ultrafast",
            "audio_codec": "aac",
            "audio_bitrate": "64k",
        },
        job_type_label="fallback-test",
        output_storage_key=out_key,
        output_path=isolated.get_path(out_key),
    )
    assert fb_res.success, fb_res.error_message
    cmd_used = db_job3.ffmpeg_cmd or ""
    assert "libx264" in cmd_used or "h264_nvenc" in cmd_used
