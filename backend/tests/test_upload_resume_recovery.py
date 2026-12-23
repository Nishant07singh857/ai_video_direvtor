"""Upload performance + restart recovery (drive-video test kamiyan, 2026-12-23).

Covers: startup recovery of stuck UPLOADED/PROCESSING media, bounded parallel
processing with dedupe, resumable chunked upload, processing-status API,
retry without re-upload, and proxy/thumbnail fast path (skip-existing).
"""

import asyncio
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import MediaAsset, MediaStatus, MediaType, VideoShot
from app.services import media_pipeline as pipeline
from app.services.storage import get_storage_service


def _make_video(path: Path, seconds: float = 2.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size=320x240:rate=10",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(path),
        ],
        check=True, capture_output=True,
    )
    return path


async def _add_media(db_session, project, status, *, with_file=True, name="clip.mp4"):
    storage_key = f"projects/{project.id}/{uuid.uuid4()}.mp4"
    if with_file:
        _make_video(Path(get_storage_service().get_path(storage_key)))
    media = MediaAsset(
        id=uuid.uuid4(),
        project_id=project.id,
        original_filename=name,
        storage_key=storage_key,
        media_type=MediaType.VIDEO,
        mime_type="video/mp4",
        file_size=1024,
        checksum="x" * 64,
        status=status,
    )
    db_session.add(media)
    await db_session.commit()
    await db_session.refresh(media)
    return media


async def _status(db_session, media_id):
    db_session.expire_all()
    media = await db_session.get(MediaAsset, media_id)
    return media.status, media.error_message


# ---------------------------------------------------------------
# Restart recovery
# ---------------------------------------------------------------

async def test_restart_recovery_requeues_stuck_media(db_session, test_project):
    """Simulate a restart: media stuck PROCESSING/UPLOADED, one file gone."""
    stuck_processing = await _add_media(db_session, test_project, MediaStatus.PROCESSING)
    stuck_uploaded = await _add_media(db_session, test_project, MediaStatus.UPLOADED)
    missing = await _add_media(
        db_session, test_project, MediaStatus.PROCESSING, with_file=False
    )

    summary = await pipeline.recover_stuck_media()
    assert summary["scanned"] == 3
    assert summary["requeued"] == 2
    assert summary["failed_missing_file"] == 1

    await pipeline.wait_for_idle(timeout=60)

    # Capture ids first: _status expires the session identity map.
    ready_ids = [stuck_processing.id, stuck_uploaded.id]
    missing_id = missing.id
    for media_id in ready_ids:
        status, error = await _status(db_session, media_id)
        assert status == MediaStatus.READY, error
        shots = (
            await db_session.execute(
                select(VideoShot).where(VideoShot.media_asset_id == media_id)
            )
        ).scalars().all()
        assert len(shots) >= 1

    status, error = await _status(db_session, missing_id)
    assert status == MediaStatus.FAILED
    assert "re-upload" in (error or "")

    # Idempotent: a second recovery pass finds nothing stuck.
    again = await pipeline.recover_stuck_media()
    assert again["scanned"] == 0
    assert again["requeued"] == 0


async def test_recovery_does_not_duplicate_shots(db_session, test_project):
    media = await _add_media(db_session, test_project, MediaStatus.PROCESSING)
    await pipeline.recover_stuck_media()
    await pipeline.wait_for_idle(timeout=60)
    first = (
        await db_session.execute(
            select(VideoShot).where(VideoShot.media_asset_id == media.id)
        )
    ).scalars().all()

    # Force a full re-run (crash-mid-analysis redo): rows are replaced.
    assert pipeline.enqueue_media_processing(media.id, force=True)
    await pipeline.wait_for_idle(timeout=60)
    second = (
        await db_session.execute(
            select(VideoShot).where(VideoShot.media_asset_id == media.id)
        )
    ).scalars().all()
    assert len(second) == len(first)


# ---------------------------------------------------------------
# Bounded parallel processing + dedupe
# ---------------------------------------------------------------

async def test_enqueue_dedupes_inflight(monkeypatch):
    calls = 0

    async def slow_process(media_id, *, force=False):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.2)
        return True

    monkeypatch.setattr(pipeline, "process_media_now", slow_process)
    media_id = uuid.uuid4()
    assert pipeline.enqueue_media_processing(media_id) is True
    assert pipeline.enqueue_media_processing(media_id) is False
    await pipeline.wait_for_idle(timeout=10)
    assert calls == 1
    # After completion it can be queued again.
    assert pipeline.enqueue_media_processing(media_id) is True
    await pipeline.wait_for_idle(timeout=10)
    assert calls == 2


async def test_parallel_processing_is_bounded(monkeypatch):
    running = 0
    max_running = 0

    async def fake_process(media_id, *, force=False):
        nonlocal running, max_running
        running += 1
        max_running = max(max_running, running)
        await asyncio.sleep(0.3)
        running -= 1
        return True

    monkeypatch.setattr(pipeline, "process_media_now", fake_process)
    monkeypatch.setattr(pipeline, "ANALYSIS_SEMAPHORE", asyncio.Semaphore(3))

    start = time.monotonic()
    for _ in range(6):
        assert pipeline.enqueue_media_processing(uuid.uuid4())
    await pipeline.wait_for_idle(timeout=10)
    elapsed = time.monotonic() - start

    # 6 x 0.3s: sequential would be 1.8s; bound=3 finishes in ~0.6s.
    assert elapsed < 1.2, f"not parallel: {elapsed:.2f}s"
    assert 2 <= max_running <= 3, f"bound violated: max_running={max_running}"


# ---------------------------------------------------------------
# Proxy / thumbnail fast path
# ---------------------------------------------------------------

async def test_proxy_thumbnail_skip_existing_and_atomic(tmp_path):
    from app.services.media_processing import generate_proxy, generate_thumbnail

    source = _make_video(tmp_path / "src.mp4")
    proxy_dir = tmp_path / "proxy"
    proxy = Path(await generate_proxy("m1", str(source), str(proxy_dir)))
    assert proxy.is_file() and proxy.stat().st_size > 0
    mtime = proxy.stat().st_mtime_ns

    again = Path(await generate_proxy("m1", str(source), str(proxy_dir)))
    assert again == proxy
    assert again.stat().st_mtime_ns == mtime  # no re-encode

    thumb = Path(
        await generate_thumbnail(
            str(source), media_id="m1", project_id="p1",
            output_path=str(tmp_path / "thumbs" / "m1.jpg"),
        )
    )
    assert thumb.is_file() and thumb.stat().st_size > 0
    thumb_mtime = thumb.stat().st_mtime_ns
    await generate_thumbnail(
        str(source), media_id="m1", project_id="p1", output_path=str(thumb)
    )
    assert thumb.stat().st_mtime_ns == thumb_mtime

    # No partial/temp files are left behind at final locations.
    assert not list(tmp_path.rglob("*.tmp-*"))


# ---------------------------------------------------------------
# Chunked resumable upload + status API (end to end)
# ---------------------------------------------------------------

async def test_chunked_upload_resume_and_status(
    client, auth_headers, test_project, tmp_path
):
    video = _make_video(tmp_path / "big.mp4", seconds=2.0)
    data = video.read_bytes()
    third = len(data) // 3
    base = f"{settings.API_V1_PREFIX}/projects/{test_project.id}/media"

    init = await client.post(
        f"{base}/uploads",
        json={"filename": "big.mp4", "content_type": "video/mp4",
              "total_size": len(data)},
        headers=auth_headers,
    )
    assert init.status_code == 201, init.text
    upload_id = init.json()["upload_id"]
    assert init.json()["received_bytes"] == 0

    # Gap chunk is rejected with the authoritative resume offset.
    gap = await client.put(
        f"{base}/uploads/{upload_id}/chunk?offset={third}",
        content=data[third:2 * third], headers=auth_headers,
    )
    assert gap.status_code == 409

    first = await client.put(
        f"{base}/uploads/{upload_id}/chunk?offset=0",
        content=data[:third], headers=auth_headers,
    )
    assert first.status_code == 200, first.text
    assert first.json()["received_bytes"] == third

    # Retried duplicate chunk: acknowledged, not double-written.
    dup = await client.put(
        f"{base}/uploads/{upload_id}/chunk?offset=0",
        content=data[:third], headers=auth_headers,
    )
    assert dup.status_code == 200
    assert dup.json()["received_bytes"] == third

    # Resume discovery (what a client does after a disconnect/restart).
    state = await client.get(f"{base}/uploads/{upload_id}", headers=auth_headers)
    assert state.json()["received_bytes"] == third
    assert state.json()["status"] == "uploading"

    for offset in (third, 2 * third):
        resp = await client.put(
            f"{base}/uploads/{upload_id}/chunk?offset={offset}",
            content=data[offset:offset + third] if offset == third else data[offset:],
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ready_to_complete"

    complete = await client.post(
        f"{base}/uploads/{upload_id}/complete", json={}, headers=auth_headers
    )
    assert complete.status_code == 201, complete.text
    media_id = complete.json()["id"]

    # Idempotent complete returns the same media.
    again = await client.post(
        f"{base}/uploads/{upload_id}/complete", json={}, headers=auth_headers
    )
    assert again.status_code == 201
    assert again.json()["id"] == media_id

    await pipeline.wait_for_idle(timeout=60)

    status_resp = await client.get(
        f"{settings.API_V1_PREFIX}/media/{media_id}/processing-status",
        headers=auth_headers,
    )
    assert status_resp.status_code == 200, status_resp.text
    body = status_resp.json()
    assert body["status"] == "ready", body
    assert body["progress_percent"] == 100
    assert body["thumbnail_ready"] is True
    assert body["proxy_ready"] is True

    batch = await client.get(f"{base}/processing-status", headers=auth_headers)
    assert batch.status_code == 200, batch.text
    assert batch.json()["counts_by_status"].get("ready") == 1


async def test_retry_processing_without_reupload(
    client, auth_headers, test_project, db_session
):
    media = await _add_media(db_session, test_project, MediaStatus.FAILED)
    resp = await client.post(
        f"{settings.API_V1_PREFIX}/media/{media.id}/retry-processing",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["queued"] is True

    media_id = media.id
    await pipeline.wait_for_idle(timeout=60)
    status, error = await _status(db_session, media_id)
    assert status == MediaStatus.READY, error

    # READY media: retry is a no-op (derivatives only).
    resp = await client.post(
        f"{settings.API_V1_PREFIX}/media/{media_id}/retry-processing",
        headers=auth_headers,
    )
    assert resp.json()["queued"] is False


@pytest.mark.parametrize("filename", ["evil.exe", "../clip.mp4.exe"])
async def test_chunked_upload_rejects_bad_extension(
    client, auth_headers, test_project, filename
):
    resp = await client.post(
        f"{settings.API_V1_PREFIX}/projects/{test_project.id}/media/uploads",
        json={"filename": filename, "content_type": "video/mp4", "total_size": 10},
        headers=auth_headers,
    )
    assert resp.status_code == 400
