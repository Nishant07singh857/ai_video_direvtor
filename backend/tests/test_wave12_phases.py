"""Integration tests for Wave 12 enhancements (Phases 6, 23, 30, 33, 34, 39, 42, 45)."""

from __future__ import annotations

import hashlib
import io
import uuid

import pytest
from PIL import Image

from app.models.analysis import TranscriptSegment
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline, TimelineStatus
from app.models.rendering import RenderCache
from app.services.storage import get_storage_service


async def _make_asset(db_session, project) -> MediaAsset:
    img = Image.new("RGB", (64, 64), color=(100, 150, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()
    aid = uuid.uuid4()
    key = f"projects/{project.id}/{aid}.png"
    get_storage_service().save(key, io.BytesIO(data))
    asset = MediaAsset(
        id=aid,
        project_id=project.id,
        original_filename="clip.png",
        storage_key=key,
        media_type=MediaType.VIDEO,
        mime_type="video/mp4",
        file_size=len(data),
        checksum=hashlib.sha256(data).hexdigest(),
        status=MediaStatus.READY,
    )
    db_session.add(asset)
    await db_session.commit()
    await db_session.refresh(asset)
    return asset


async def _make_two_clip_timeline(db_session, project, asset: MediaAsset) -> Timeline:
    tl = Timeline(
        id=uuid.uuid4(),
        project_id=project.id,
        version_number=1,
        timeline_json={
            "schema": "ai-video-director-timeline-v1",
            "fps": 30,
            "tracks": [
                {
                    "id": "v1",
                    "type": "video",
                    "track_index": 0,
                    "clips": [
                        {
                            "id": "c1",
                            "source": {"media_asset_id": str(asset.id), "storage_key": asset.storage_key},
                            "source_start": 1.0,
                            "source_end": 5.0,
                            "timeline_start": 0.0,
                            "timeline_duration": 4.0,
                        },
                        {
                            "id": "c2",
                            "source": {"media_asset_id": str(asset.id), "storage_key": asset.storage_key},
                            "source_start": 0.0,
                            "source_end": 6.0,
                            "timeline_start": 4.0,
                            "timeline_duration": 6.0,
                        },
                    ],
                }
            ],
            "total_duration": 10.0,
        },
        total_duration=10.0,
        status=TimelineStatus.DRAFT,
    )
    db_session.add(tl)
    await db_session.commit()
    await db_session.refresh(tl)
    return tl


@pytest.mark.asyncio
async def test_phase6_advanced_trims_and_cache_invalidation(client, auth_headers, test_project, db_session):
    asset = await _make_asset(db_session, test_project)
    tl = await _make_two_clip_timeline(db_session, test_project, asset)

    cache = RenderCache(
        project_id=test_project.id,
        timeline_id=tl.id,
        cache_key="preview-hash-1",
        storage_key="cache/preview-hash-1.mp4",
        size_bytes=1024,
        is_valid=True,
    )
    db_session.add(cache)
    await db_session.commit()

    # Roll edit shifts cut boundary +1s without changing 10.0s total duration
    roll_resp = await client.post(
        f"/api/v1/projects/{test_project.id}/timelines/{tl.id}/trim-advanced",
        json={"mode": "roll_edit", "clip_id": "c1", "delta_seconds": 1.0},
        headers=auth_headers,
    )
    assert roll_resp.status_code == 200, roll_resp.text
    rolled = roll_resp.json()["timeline_json"]["tracks"][0]["clips"]
    assert rolled[0]["timeline_duration"] == pytest.approx(5.0)
    assert rolled[1]["timeline_start"] == pytest.approx(5.0)
    assert rolled[1]["timeline_duration"] == pytest.approx(5.0)

    # RenderCache for timeline should have been invalidated automatically
    cache_resp = await client.get(
        f"/api/v1/rendering/projects/{test_project.id}/cache",
        headers=auth_headers,
    )
    assert cache_resp.status_code == 200
    assert cache_resp.json()["entries"][0]["is_valid"] is False

    # Slip clip moves source_start/end keeping timeline window fixed
    slip_resp = await client.post(
        f"/api/v1/projects/{test_project.id}/timelines/{tl.id}/trim-advanced",
        json={"mode": "slip_clip", "clip_id": "c1", "delta_seconds": 0.5},
        headers=auth_headers,
    )
    assert slip_resp.status_code == 200
    slipped = slip_resp.json()["timeline_json"]["tracks"][0]["clips"][0]
    assert slipped["source_start"] == pytest.approx(1.5)
    assert slipped["timeline_duration"] == pytest.approx(5.0)

    # Ripple trim shortens c1 by 1.0s and ripples c2 left by 1.0s
    rip_resp = await client.post(
        f"/api/v1/projects/{test_project.id}/timelines/{tl.id}/trim-advanced",
        json={"mode": "ripple_trim", "clip_id": "c1", "delta_seconds": -1.0, "edge": "end"},
        headers=auth_headers,
    )
    assert rip_resp.status_code == 200
    rip_clips = rip_resp.json()["timeline_json"]["tracks"][0]["clips"]
    assert rip_clips[0]["timeline_duration"] == pytest.approx(4.0)
    assert rip_clips[1]["timeline_start"] == pytest.approx(4.0)


@pytest.mark.asyncio
async def test_phase30_collaboration_locks_and_cursors(client, auth_headers, test_project, db_session):
    asset = await _make_asset(db_session, test_project)
    tl = await _make_two_clip_timeline(db_session, test_project, asset)

    lock_res = await client.post(f"/api/v1/collaboration/timelines/{tl.id}/lock", headers=auth_headers)
    assert lock_res.status_code == 200
    assert lock_res.json()["timeline_id"] == str(tl.id)

    get_lock = await client.get(f"/api/v1/collaboration/timelines/{tl.id}/lock", headers=auth_headers)
    assert get_lock.status_code == 200
    assert get_lock.json()["locked"] is True

    cur_res = await client.post(
        f"/api/v1/collaboration/timelines/{tl.id}/cursor",
        json={"position_seconds": 3.25, "track_id": "v1"},
        headers=auth_headers,
    )
    assert cur_res.status_code == 200

    list_cur = await client.get(f"/api/v1/collaboration/timelines/{tl.id}/cursors", headers=auth_headers)
    assert list_cur.status_code == 200
    assert list_cur.json()["cursors"][0]["position"]["position_seconds"] == pytest.approx(3.25)

    rel_res = await client.delete(f"/api/v1/collaboration/timelines/{tl.id}/lock", headers=auth_headers)
    assert rel_res.status_code == 204


@pytest.mark.asyncio
async def test_phase23_33_34_39_42_45_capabilities_subtitles_shorts_signed_eval_admin(
    client, auth_headers, test_project, db_session
):
    asset = await _make_asset(db_session, test_project)
    tl = await _make_two_clip_timeline(db_session, test_project, asset)

    # Phase 23 GPU/FFmpeg encoder probe
    caps = await client.get("/api/v1/rendering/capabilities", headers=auth_headers)
    assert caps.status_code == 200
    assert "hardware_encoders" in caps.json()

    # Phase 33 Subtitle SRT synthesis fallback from persisted TranscriptSegment rows
    seg = TranscriptSegment(
        media_asset_id=asset.id,
        start_time=0.0,
        end_time=2.5,
        text="Welcome to the AI Video Director demo.",
    )
    db_session.add(seg)
    await db_session.commit()

    srt_res = await client.get(f"/api/v1/analysis/subtitles/{asset.id}", headers=auth_headers)
    assert srt_res.status_code == 200
    assert "00:00:00,000 --> 00:00:02,500" in srt_res.text
    assert "Welcome to the AI Video Director demo." in srt_res.text

    # Phase 34 Autonomous Shorts Slicer
    shorts_res = await client.post(
        "/api/v1/social-ai/auto-shorts",
        json={"timeline_id": str(tl.id), "platform": "youtube_shorts", "max_clips": 3, "max_seconds": 5},
        headers=auth_headers,
    )
    assert shorts_res.status_code == 200, shorts_res.text
    shorts = shorts_res.json()["shorts"]
    assert len(shorts) == 2
    assert shorts[0]["aspect_ratio"] == "9:16"
    assert "crop=" in shorts[0]["ffmpeg_vf"]

    # Phase 39 Signed time-limited media URL
    sig_meta = await client.get(f"/api/v1/media/{asset.id}/signed-url", headers=auth_headers)
    assert sig_meta.status_code == 200
    signed_url = sig_meta.json()["signed_url"]

    # Stream without Authorization header using valid signature
    ok_stream = await client.get(signed_url)
    assert ok_stream.status_code == 200
    assert len(ok_stream.content) > 0

    bad_stream = await client.get(f"{signed_url[:-4]}0000")
    assert bad_stream.status_code == 403

    # Phase 42 AI Evaluation Regression Suite & Phase 45 Admin Ops endpoints
    eval_res = await client.post("/api/v1/ai-critic/evaluate-suite", headers=auth_headers)
    assert eval_res.status_code == 200
    assert eval_res.json()["pass_rate"] == 1.0

    adm_proj = await client.get("/api/v1/admin/system/projects", headers=auth_headers)
    assert adm_proj.status_code == 200
    assert len(adm_proj.json()["projects"]) >= 1
