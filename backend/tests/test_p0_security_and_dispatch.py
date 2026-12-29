"""P0 Proof Tests: Auth/JTI/CSRF, Private Signed Media, Real Backup/Restore, Config Secrets, Render Job Dispatch & Editing Contracts."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

import pytest
import yaml
from sqlalchemy import select

from app.core.config import Settings, settings
from app.models import MediaAsset, Project, RenderJob, RenderPreset, RenderPresetPlatform, User
from app.models.phase4 import Timeline, TimelineStatus
from app.core.security import get_password_hash


def _ffmpeg_generate_test_mp4(path: Path, duration: float = 1.0) -> bytes:
    cmd = [
        "ffmpeg",
        "-y",
        "-f", "lavfi",
        "-i", f"testsrc=duration={duration}:size=160x120:rate=10",
        "-f", "lavfi",
        "-i", f"sine=frequency=440:duration={duration}",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path.read_bytes()


def _ffprobe_json(path: Path) -> dict:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v", "error",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(proc.stdout)


@pytest.mark.asyncio
async def test_p0_1_auth_lifecycle_csrf_and_jti_revocation(client):
    # Unauthenticated protected route must reject 401
    unauth = await client.get("/api/v1/projects")
    assert unauth.status_code == 401

    # Register a new user
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "p0_user@example.com",
            "password": "StrongPassword123!",
            "full_name": "P0 User",
        },
    )
    assert reg.status_code == 201, reg.text
    assert reg.json()["email"] == "p0_user@example.com"

    # Wrong password rejected 401
    bad_login = await client.post(
        "/api/v1/auth/login",
        data={"username": "p0_user@example.com", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401

    # Valid login returns Bearer token and HttpOnly + CSRF cookies
    login = await client.post(
        "/api/v1/auth/login",
        data={"username": "p0_user@example.com", "password": "StrongPassword123!"},
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    csrf_token = login.cookies.get("csrf_token")
    assert "access_token" in login.cookies
    assert csrf_token

    # Cookie auth accesses /auth/me and /projects
    assert (await client.get("/api/v1/auth/me")).status_code == 200
    assert (await client.get("/api/v1/projects")).status_code == 200

    # Cookie-authenticated state change without X-CSRF-Token must 403
    no_csrf_create = await client.post(
        "/api/v1/projects",
        json={"name": "Blocked Without CSRF"},
    )
    assert no_csrf_create.status_code == 403

    # Cookie-authenticated state change WITH matching X-CSRF-Token succeeds
    with_csrf_create = await client.post(
        "/api/v1/projects",
        json={"name": "Allowed With CSRF"},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert with_csrf_create.status_code == 201

    # Logout without CSRF fails 403; logout with CSRF succeeds 200
    assert (await client.post("/api/v1/auth/logout")).status_code == 403
    logout = await client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert logout.status_code == 200

    # Session cookie cleared -> 401
    assert (await client.get("/api/v1/auth/me")).status_code == 401

    # Replaying old Bearer token after logout is rejected 401 via JTI revocation
    client.cookies.clear()
    replay = await client.get(
        "/api/v1/projects",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert replay.status_code == 401


@pytest.mark.asyncio
async def test_p0_2_media_not_public_and_signed_urls_enforced(
    client, db_session, auth_headers, test_project, tmp_path
):
    video_bytes = _ffmpeg_generate_test_mp4(tmp_path / "sample.mp4", duration=0.8)
    upload = await client.post(
        f"/api/v1/projects/{test_project.id}/media",
        files={"file": ("sample.mp4", io.BytesIO(video_bytes), "video/mp4")},
        headers=auth_headers,
    )
    assert upload.status_code == 201, upload.text
    media_id = upload.json()["id"]
    media_row = await db_session.get(MediaAsset, uuid.UUID(media_id))
    assert media_row is not None
    storage_key = media_row.storage_key

    # Direct static path under /media must NEVER be served (404)
    direct = await client.get(f"/media/{storage_key}")
    assert direct.status_code == 404

    # Proxy-status & waveform require authentication (401 without token)
    assert (await client.get(f"/api/v1/media/{media_id}/proxy-status")).status_code == 401
    assert (await client.get(f"/api/v1/media/{media_id}/waveform")).status_code == 401

    # Owner gets signed URL and streams 200
    signed_meta = await client.get(f"/api/v1/media/{media_id}/signed-url", headers=auth_headers)
    assert signed_meta.status_code == 200
    signed_url = signed_meta.json()["signed_url"]
    streamed = await client.get(signed_url)
    assert streamed.status_code == 200
    assert streamed.content == video_bytes

    # Another user gets 404 requesting a signed URL (existence hiding)
    # and 403 streaming with their credentials + someone else's signature
    other = User(
        email="other_p0@example.com",
        hashed_password=get_password_hash("OtherPass123!"),
        full_name="Other User",
    )
    db_session.add(other)
    await db_session.commit()
    other_login = await client.post(
        "/api/v1/auth/login",
        data={"username": "other_p0@example.com", "password": "OtherPass123!"},
    )
    other_token = other_login.json()["access_token"]
    client.cookies.clear()
    other_headers = {"Authorization": f"Bearer {other_token}"}

    wrong_user_req = await client.get(f"/api/v1/media/{media_id}/signed-url", headers=other_headers)
    assert wrong_user_req.status_code == 404
    wrong_user_stream = await client.get(signed_url, headers=other_headers)
    assert wrong_user_stream.status_code == 403

    # Expired signed URL -> 403
    from app.api.media import _sign_media_access
    expired_ts = int(time.time()) - 10
    expired_sig = _sign_media_access(str(media_id), expired_ts, kind="source")
    expired_resp = await client.get(
        f"/api/v1/media/{media_id}/signed?expires={expired_ts}&kind=source&sig={expired_sig}"
    )
    assert expired_resp.status_code == 403


@pytest.mark.asyncio
async def test_p0_3_real_zip_backup_checksum_and_full_restore(
    client, db_session, auth_headers, test_project, tmp_path
):
    from app.services.storage import get_storage_service

    video_bytes = _ffmpeg_generate_test_mp4(tmp_path / "backup_clip.mp4", duration=0.8)
    expected_sha = hashlib.sha256(video_bytes).hexdigest()

    upload = await client.post(
        f"/api/v1/projects/{test_project.id}/media",
        files={"file": ("backup_clip.mp4", io.BytesIO(video_bytes), "video/mp4")},
        headers=auth_headers,
    )
    assert upload.status_code == 201, upload.text
    media_id = upload.json()["id"]
    media_row = await db_session.get(MediaAsset, uuid.UUID(media_id))
    assert media_row is not None
    storage_key = media_row.storage_key

    tl = Timeline(
        id=uuid.uuid4(),
        project_id=test_project.id,
        version_number=3,
        timeline_json={
            "schema": "ai-video-director-timeline-v1",
            "tracks": [
                {
                    "id": "v1",
                    "type": "video",
                    "track_index": 0,
                    "clips": [
                        {
                            "id": "c1",
                            "source": {"media_asset_id": str(media_id), "storage_key": storage_key},
                            "source_start": 0.0,
                            "source_end": 0.8,
                            "timeline_start": 0.0,
                            "timeline_duration": 0.8,
                        }
                    ],
                }
            ],
            "total_duration": 0.8,
        },
        total_duration=0.8,
        status=TimelineStatus.DRAFT,
    )
    db_session.add(tl)
    await db_session.commit()

    backup_resp = await client.post(
        f"/api/v1/admin/system/backup/{test_project.id}",
        headers=auth_headers,
    )
    assert backup_resp.status_code == 200, backup_resp.text
    b_data = backup_resp.json()
    backup_filename = b_data["filename"]
    assert "path" not in b_data  # absolute server path must not leak
    zip_path = Path(settings.BACKUPS_ROOT) / backup_filename
    assert zip_path.exists()

    # Backup directory must never live inside MEDIA_STORAGE_ROOT or be served under /media
    media_root = Path(settings.MEDIA_STORAGE_ROOT).resolve()
    assert media_root not in zip_path.resolve().parents
    assert (await client.get(f"/media/_backups/{backup_filename}")).status_code == 404
    assert (await client.get(f"/media/{backup_filename}")).status_code == 404

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        assert "project_scoped_dump.json" in names
        assert "manifest.json" in names
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["project"]["id"] == str(test_project.id)
        assert len(manifest["media_assets"]) == 1
        assert manifest["media_assets"][0]["sha256"] == expected_sha
        media_arc = manifest["media_assets"][0]["archive_path"]
        assert hashlib.sha256(zf.read(media_arc)).hexdigest() == expected_sha

    # Tampered archive must fail checksum verification cleanly (400)
    bad_name = "tampered_" + backup_filename
    bad_zip = zip_path.parent / bad_name
    with zipfile.ZipFile(zip_path, "r") as zin, zipfile.ZipFile(bad_zip, "w") as zout:
        for item in zin.infolist():
            content = zin.read(item.filename)
            if item.filename.startswith("media/"):
                content = b"CORRUPTED_BYTES"
            zout.writestr(item, content)

    bad_restore = await client.post(
        "/api/v1/admin/system/restore",
        json={"filename": bad_name},
        headers=auth_headers,
    )
    assert bad_restore.status_code == 400
    assert "checksum" in bad_restore.json()["detail"].lower()

    # Delete BOTH media file on disk and the project from DB (cascades media & timeline)
    storage = get_storage_service()
    disk_file = Path(storage.get_path(storage_key))
    if disk_file.exists():
        disk_file.unlink()
    await client.delete(f"/api/v1/projects/{test_project.id}", headers=auth_headers)
    assert (await client.get(f"/api/v1/projects/{test_project.id}", headers=auth_headers)).status_code == 404

    # Real restore brings back Project, Timeline, and exact SHA-256 media bytes
    restore = await client.post(
        "/api/v1/admin/system/restore",
        json={"filename": backup_filename},
        headers=auth_headers,
    )
    assert restore.status_code == 200, restore.text
    assert restore.json()["media_assets_restored"] == 1
    assert restore.json()["timelines_restored"] == 1

    restored_proj = await client.get(f"/api/v1/projects/{test_project.id}", headers=auth_headers)
    assert restored_proj.status_code == 200
    assert disk_file.exists()
    assert hashlib.sha256(disk_file.read_bytes()).hexdigest() == expected_sha


def test_p0_4_settings_and_prod_compose_hygiene():
    # Production requires non-empty SECRET_KEY and forbids default postgres:postgres DB URL
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="",
            DATABASE_URL="postgresql+asyncpg://app:StrongPass@db:5432/prod",
            DATABASE_URL_SYNC="postgresql://app:StrongPass@db:5432/prod",
        )

    with pytest.raises(ValueError, match="DATABASE_URL"):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="x" * 40,
            DATABASE_URL="postgresql+asyncpg://postgres:postgres@db:5432/prod",
            DATABASE_URL_SYNC="postgresql://postgres:postgres@db:5432/prod",
        )

    repo_root = Path(__file__).resolve().parents[2]
    compose = yaml.safe_load((repo_root / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    for svc_name in ("api", "worker-render", "worker-ai", "worker-maintenance"):
        vols = services[svc_name]["volumes"]
        assert any("media_data:" in v for v in vols), f"{svc_name} missing shared media_data volume"
        env = [str(e) for e in services[svc_name]["environment"]]
        assert any(e.startswith("MEDIA_STORAGE_ROOT=") for e in env)
        if svc_name == "api":
            assert any(e.startswith("BACKUPS_ROOT=") for e in env)


@pytest.mark.asyncio
async def test_p0_5_post_rendering_jobs_dispatches_and_produces_mp4(
    client, db_session, auth_headers, test_project, tmp_path
):
    from app.services.storage import get_storage_service

    video_bytes = _ffmpeg_generate_test_mp4(tmp_path / "render_src.mp4", duration=1.0)
    upload = await client.post(
        f"/api/v1/projects/{test_project.id}/media",
        files={"file": ("render_src.mp4", io.BytesIO(video_bytes), "video/mp4")},
        headers=auth_headers,
    )
    assert upload.status_code == 201, upload.text
    asset = upload.json()
    asset_row = await db_session.get(MediaAsset, uuid.UUID(asset["id"]))
    assert asset_row is not None

    preset = RenderPreset(
        id=uuid.uuid4(),
        name="YouTube 1080p",
        width=320,
        height=240,
        fps=10,
        video_codec="libx264",
        audio_codec="aac",
        video_bitrate="400k",
        audio_bitrate="96k",
        pixel_format="yuv420p",
        preset="ultrafast",
        crf=28,
        platform=RenderPresetPlatform.YOUTUBE,
        is_default=True,
    )
    db_session.add(preset)

    tl = Timeline(
        id=uuid.uuid4(),
        project_id=test_project.id,
        version_number=1,
        timeline_json={
            "schema": "ai-video-director-timeline-v1",
            "fps": 10,
            "resolution": {"width": 320, "height": 240},
            "tracks": [
                {
                    "id": "v1",
                    "type": "video",
                    "track_index": 0,
                    "clips": [
                        {
                            "id": "c1",
                            "source": {"media_asset_id": asset["id"], "storage_key": asset_row.storage_key},
                            "source_start": 0.0,
                            "source_end": 1.0,
                            "timeline_start": 0.0,
                            "timeline_duration": 1.0,
                        }
                    ],
                }
            ],
            "total_duration": 1.0,
        },
        total_duration=1.0,
        status=TimelineStatus.DRAFT,
    )
    db_session.add(tl)
    await db_session.commit()

    create_resp = await client.post(
        "/api/v1/rendering/jobs",
        json={"timeline_id": str(tl.id), "preset_name": "YouTube 1080p"},
        headers=auth_headers,
    )
    assert create_resp.status_code == 201, create_resp.text
    job_id = create_resp.json()["job_id"]

    status_val = "queued"
    for _ in range(100):
        await asyncio.sleep(0.1)
        prog = await client.get(f"/api/v1/rendering/jobs/{job_id}/progress", headers=auth_headers)
        assert prog.status_code == 200
        status_val = prog.json()["status"]
        if status_val in ("completed", "failed"):
            break

    assert status_val == "completed", f"Render job stuck or failed: {status_val}"

    job = (await db_session.execute(select(RenderJob).where(RenderJob.id == uuid.UUID(job_id)))).scalar_one()
    out_path = Path(get_storage_service().get_path(job.output_storage_key))
    assert out_path.exists()
    probe = _ffprobe_json(out_path)
    video_streams = [s for s in probe["streams"] if s.get("codec_type") == "video"]
    assert len(video_streams) >= 1
    assert float(probe["format"]["duration"]) > 0.5


@pytest.mark.asyncio
async def test_p0_6_nl_preview_apply_edit_transition_and_version_label(
    client, db_session, auth_headers, test_project
):
    tl = Timeline(
        id=uuid.uuid4(),
        project_id=test_project.id,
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
                            "source": {"storage_key": "clip1.mp4"},
                            "source_start": 0.0,
                            "source_end": 5.0,
                            "timeline_start": 0.0,
                            "timeline_duration": 5.0,
                        },
                        {
                            "id": "c2",
                            "source": {"storage_key": "clip2.mp4"},
                            "source_start": 0.0,
                            "source_end": 5.0,
                            "timeline_start": 5.0,
                            "timeline_duration": 5.0,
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

    # Create a real project version snapshot via API
    ver_create = await client.post(
        f"/api/v1/projects/{test_project.id}/versions",
        json={"label": "Initial Draft", "timeline_id": str(tl.id)},
        headers=auth_headers,
    )
    assert ver_create.status_code == 200, ver_create.text
    ver_id = ver_create.json()["version_id"]

    # Unrecognised command returns empty ops & unknown intent without faking edits
    unknown_resp = await client.post(
        "/api/v1/editing/nl-command",
        json={"project_id": str(test_project.id), "timeline_id": str(tl.id), "command": "xyzzy plugh", "apply": False},
        headers=auth_headers,
    )
    assert unknown_resp.status_code == 200
    assert unknown_resp.json()["operations"] == []
    assert unknown_resp.json()["json_patch"] == []
    assert unknown_resp.json()["intent"]["intent_type"] == "unknown"

    # Recognized preview command (apply=false) does NOT mutate timeline yet
    preview_resp = await client.post(
        "/api/v1/editing/nl-command",
        json={
            "project_id": str(test_project.id),
            "timeline_id": str(tl.id),
            "command": "Make clip c1 2x faster",
            "apply": False,
        },
        headers=auth_headers,
    )
    assert preview_resp.status_code == 200, preview_resp.text
    p_data = preview_resp.json()
    assert p_data["applied"] is False
    assert len(p_data["json_patch"]) > 0

    await db_session.refresh(tl)
    assert tl.version_number == 1

    # Confirm via /edits applies patch & increments version
    edit_resp = await client.post(
        f"/api/v1/projects/{test_project.id}/timelines/{tl.id}/edits",
        json={
            "operation_type": "move",
            "parameters": {"json_patch": p_data["json_patch"]},
            "json_patch": p_data["json_patch"],
        },
        headers=auth_headers,
    )
    assert edit_resp.status_code == 200, edit_resp.text
    assert edit_resp.json()["version_number"] == 2

    # Persistent version label update
    label_resp = await client.patch(
        f"/api/v1/projects/{test_project.id}/versions/{ver_id}",
        json={"label": "Renamed Cut V1"},
        headers=auth_headers,
    )
    assert label_resp.status_code == 200, label_resp.text
    assert label_resp.json()["label"] == "Renamed Cut V1"

    # Real transition endpoint persists transition on clip
    trans_resp = await client.post(
        "/api/v1/effects/transition",
        json={
            "clip_id": "c1",
            "next_clip_id": "c2",
            "transition_type": "dissolve",
            "duration_seconds": 0.75,
        },
        headers=auth_headers,
    )
    assert trans_resp.status_code == 200, trans_resp.text
    assert trans_resp.json()["transition"]["type"] == "dissolve"

    # Color wheels full-grade filter check
    cw_resp = await client.post(
        "/api/v1/color-wheels/full-grade",
        json={"lift": {"r": 0.1, "g": -0.05, "b": 0.0}, "exposure": 0.2, "contrast": 1.1, "saturation": 1.2},
        headers=auth_headers,
    )
    assert cw_resp.status_code == 200, cw_resp.text
    assert "ffmpeg_filter" in cw_resp.json()
