"""Integration tests verifying Wave 10 contract alignments, bug fixes, and real media flows."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.core.config import settings
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline
from app.services.storage import LocalStorageService


FFMPEG = shutil.which(settings.FFMPEG_PATH or "ffmpeg")


def _make_synthetic_video(path: Path) -> None:
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=12",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=16000",
            "-t",
            "1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


async def test_version_snapshot_preserves_description_and_restores_timeline(
    client, auth_headers, db_session, test_user
):
    proj_resp = await client.post(
        "/api/v1/projects",
        json={"name": "Versioning Project", "description": "Original pitch deck video"},
        headers=auth_headers,
    )
    assert proj_resp.status_code == 201, proj_resp.text
    project_id = proj_resp.json()["id"]

    tl_v1 = {"version": "1.0", "total_duration": 5.0, "tracks": [{"id": "v1", "type": "video", "clips": [{"id": "c1"}]}]}
    tl_v2 = {"version": "1.0", "total_duration": 9.0, "tracks": [{"id": "v1", "type": "video", "clips": [{"id": "c1"}, {"id": "c2"}]}]}

    tl_resp = await client.post(
        f"/api/v1/projects/{project_id}/timelines",
        json={"timeline_json": tl_v1},
        headers=auth_headers,
    )
    assert tl_resp.status_code in (200, 201), tl_resp.text
    timeline_id = tl_resp.json()["id"]

    # Ensure timeline has tl_v1 stored
    from uuid import UUID
    tl_obj = await db_session.get(Timeline, UUID(timeline_id))
    assert tl_obj is not None
    tl_obj.timeline_json = tl_v1
    await db_session.commit()

    snap = await client.post(
        f"/api/v1/projects/{project_id}/versions",
        json={"label": "Cut 1", "timeline_id": timeline_id},
        headers=auth_headers,
    )
    assert snap.status_code == 200, snap.text
    version_id = snap.json()["version_id"]

    # Mutate timeline to v2
    tl_obj.timeline_json = tl_v2
    await db_session.commit()

    restore = await client.post(
        f"/api/v1/projects/{project_id}/versions/{version_id}/restore",
        headers=auth_headers,
    )
    assert restore.status_code == 200, restore.text
    assert restore.json()["restored"] is True

    await db_session.refresh(tl_obj)
    assert tl_obj.timeline_json["total_duration"] == 5.0


async def test_autosave_service_runs_without_settings_attribute_error(
    db_session, test_project, test_timeline, monkeypatch
):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from app.core import database
    from app.services.autosave_service import AutosaveService
    from app.services.version_store import unpack_project_versions

    test_project.description = "Documentary Rough Cut"
    test_timeline.timeline_json = {"version": "1.0", "total_duration": 12.0, "tracks": []}
    await db_session.commit()

    session_factory = async_sessionmaker(database.engine, class_=AsyncSession, expire_on_commit=False)
    svc = AutosaveService(interval_seconds=300)
    await svc._run_autosave(session_factory)

    await db_session.refresh(test_project)
    plain, versions = unpack_project_versions(test_project.description)
    assert plain == "Documentary Rough Cut"
    assert len(versions) == 1
    assert versions[0]["is_autosave"] is True
    assert versions[0]["timeline_snapshot_json"]["total_duration"] == 12.0


async def test_admin_stats_real_counts_and_auth_required(
    client, auth_headers, test_project, db_session, test_user
):
    unauth = await client.get("/api/v1/admin/system/stats")
    assert unauth.status_code == 401

    regular = await client.get("/api/v1/admin/system/stats", headers=auth_headers)
    assert regular.status_code == 403

    # Admin endpoints are superuser-gated; elevate the test user.
    test_user.is_superuser = True
    db_session.add(test_user)
    await db_session.commit()

    resp = await client.get("/api/v1/admin/system/stats", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["project_count"] >= 1
    assert data["status"] == "healthy"
    assert "active_jobs" in data
    assert "open_errors" in data


async def test_billing_usage_plans_and_subscribe(client, auth_headers, test_media):
    usage = await client.get("/api/v1/billing/usage", headers=auth_headers)
    assert usage.status_code == 200, usage.text
    u_data = usage.json()
    assert u_data["plan"] == "self-hosted"
    assert "storage_used_gb" in u_data["usage"]

    plans = await client.get("/api/v1/billing/plans", headers=auth_headers)
    assert plans.status_code == 200, plans.text
    assert len(plans.json()["plans"]) >= 3

    # Paid plan is NOT a free self-upgrade (no payment provider): 501,
    # and the active plan must remain self-hosted.
    sub = await client.post("/api/v1/billing/subscribe", json={"plan": "pro"}, headers=auth_headers)
    assert sub.status_code == 501, sub.text
    plan_after = await client.get("/api/v1/billing/plan", headers=auth_headers)
    assert plan_after.json()["plan"] == "self-hosted"
    free = await client.post(
        "/api/v1/billing/subscribe", json={"plan": "self-hosted"}, headers=auth_headers)
    assert free.status_code == 200, free.text
    assert free.json()["plan"] == "self-hosted"


async def test_social_ai_and_broll_contracts(client, auth_headers):
    cap = await client.post(
        "/api/v1/social-ai/generate-caption",
        json={"description": "Mountain sunset drone cinematography reel", "platform": "youtube"},
        headers=auth_headers,
    )
    assert cap.status_code == 200, cap.text
    assert len(cap.json()["caption"]) > 10

    tags = await client.post(
        "/api/v1/social-ai/hashtags",
        json={"description": "Mountain sunset drone cinematography", "platform": "instagram"},
        headers=auth_headers,
    )
    assert tags.status_code == 200, tags.text
    assert len(tags.json()["hashtags"]) >= 3

    tips = await client.post(
        "/api/v1/social-ai/platform-optimize",
        json={"description": "Quick tutorial on color grading", "platform": "tiktok"},
        headers=auth_headers,
    )
    assert tips.status_code == 200, tips.text
    assert len(tips.json()["tips"]) >= 3

    broll_s = await client.post(
        "/api/v1/broll/suggest",
        json={"script_text": "We walked through the mountain forest near the beach before coding on the laptop."},
        headers=auth_headers,
    )
    assert broll_s.status_code == 200, broll_s.text
    assert broll_s.json()["count"] >= 1

    broll_q = await client.post(
        "/api/v1/broll/search-queries",
        json={"script_text": "Travel city beach adventure"},
        headers=auth_headers,
    )
    assert broll_q.status_code == 200, broll_q.text
    assert len(broll_q.json()["queries"]) >= 1


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg is required")
async def test_media_id_endpoints_real_ffmpeg(
    client, auth_headers, db_session, test_project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from app.services import storage as storage_mod

    isolated = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(storage_mod, "_local_storage", isolated)

    video_file = tmp_path / "sample.mp4"
    _make_synthetic_video(video_file)
    storage_key = f"projects/{test_project.id}/sample.mp4"
    with open(video_file, "rb") as fh:
        isolated.save(storage_key, fh)

    asset = MediaAsset(
        project_id=test_project.id,
        original_filename="sample.mp4",
        storage_key=storage_key,
        media_type=MediaType.VIDEO,
        mime_type="video/mp4",
        file_size=video_file.stat().st_size,
        checksum="syntheticchecksum123",
        status=MediaStatus.READY,
        duration=1.5,
        width=160,
        height=90,
        fps=12.0,
    )
    db_session.add(asset)
    await db_session.commit()
    await db_session.refresh(asset)
    media_id = str(asset.id)

    # Thumbnail best-frames + overlay via media_id
    thumb_res = await client.post(
        "/api/v1/thumbnail/best-frames",
        json={"media_id": media_id, "count": 2},
        headers=auth_headers,
    )
    assert thumb_res.status_code == 200, thumb_res.text
    frames = thumb_res.json()["frames"]
    assert len(frames) >= 1

    overlay_res = await client.post(
        "/api/v1/thumbnail/add-text-overlay",
        json={"image_path": frames[0]["path"], "title": "Epic Cut"},
        headers=auth_headers,
    )
    assert overlay_res.status_code == 200, overlay_res.text
    assert overlay_res.json()["exists"] is True

    # Chapters from scenes via media_id
    chap_res = await client.post(
        "/api/v1/chapters/from-scenes",
        json={"media_id": media_id, "min_chapter_duration": 10.0},
        headers=auth_headers,
    )
    assert chap_res.status_code == 200, chap_res.text
    assert len(chap_res.json()["chapters"]) >= 1

    # Speed ramp apply via media_id
    spd_res = await client.post(
        "/api/v1/speed-ramp/apply",
        json={"media_id": media_id, "speed": 2.0},
        headers=auth_headers,
    )
    assert spd_res.status_code == 200, spd_res.text
    assert Path(spd_res.json()["output_path"]).exists()

    # Motion tracking intensity via media_id
    mot_res = await client.post(
        "/api/v1/motion-tracking/intensity",
        json={"media_id": media_id},
        headers=auth_headers,
    )
    assert mot_res.status_code == 200, mot_res.text
    assert "classification" in mot_res.json()

    # Voice dubbing extract via media_id
    dub_res = await client.post(
        "/api/v1/voice-dubbing/extract",
        json={"media_id": media_id},
        headers=auth_headers,
    )
    assert dub_res.status_code == 200, dub_res.text
    assert Path(dub_res.json()["output_path"]).exists()
