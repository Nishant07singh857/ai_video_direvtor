"""Team I security-high regressions (2026-12-23).

Each test pins one fixed hole:
- security-headers middleware actually wired into app.main (not just defined)
- speed-ramp / batch-export ignore client output paths (arbitrary file write)
- styles clone upload: extension allowlist + streamed size cap
- backup restore: manifest owner required, storage_key ownership, zip caps
- admin system endpoints are superuser-only
"""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.core import backup as backup_module
from app.core.backup import DatabaseBackupManager
from app.core.config import settings
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.services.storage import get_storage_service

pytestmark = pytest.mark.asyncio

API = "/api/v1"


def _make_video_bytes(tmp_path: Path, seconds: int = 2) -> bytes:
    local = tmp_path / f"src_{uuid.uuid4().hex}.mp4"
    proc = subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         f"color=c=red:s=320x240:d={seconds}:r=10",
         "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:d={seconds}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-shortest", str(local)],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    return local.read_bytes()


async def _make_asset(db_session, project, tmp_path) -> MediaAsset:
    data = _make_video_bytes(tmp_path)
    asset_id = uuid.uuid4()
    storage_key = f"projects/{project.id}/{asset_id}.mp4"
    get_storage_service().save(storage_key, io.BytesIO(data))
    asset = MediaAsset(
        id=asset_id, project_id=project.id, original_filename="src.mp4",
        storage_key=storage_key, media_type=MediaType.VIDEO,
        mime_type="video/mp4", file_size=len(data),
        checksum=hashlib.sha256(data).hexdigest(), duration=2.0,
        status=MediaStatus.READY,
    )
    db_session.add(asset)
    await db_session.commit()
    await db_session.refresh(asset)
    return asset


# ---------------------------------------------------------- wiring / headers

async def test_security_headers_wired_into_real_app(client):
    resp = await client.get(f"{API}/health/live")
    assert resp.status_code == 200
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    assert "camera=()" in resp.headers["permissions-policy"]


# ------------------------------------------------- arbitrary file write: API

async def test_speed_ramp_ignores_client_output_path(
    client, auth_headers, db_session, test_project, tmp_path, monkeypatch
):
    media_root = tmp_path / "media-root"
    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(media_root))
    asset = await _make_asset(db_session, test_project, tmp_path)
    evil = tmp_path / "evil-overwrite.mp4"
    evil.write_bytes(b"sentinel")

    resp = await client.post(
        f"{API}/speed-ramp/apply",
        json={"media_id": str(asset.id), "speed": 2.0, "output_path": str(evil)},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert evil.read_bytes() == b"sentinel"  # never touched
    out = Path(resp.json()["output_path"]).resolve()
    assert out.is_relative_to(media_root.resolve())
    assert out.is_file() and out.stat().st_size > 0


async def test_batch_export_ignores_client_output_dir_and_base_name_traversal(
    client, auth_headers, db_session, test_project, tmp_path, monkeypatch
):
    media_root = tmp_path / "media-root"
    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(media_root))
    asset = await _make_asset(db_session, test_project, tmp_path)
    evil_dir = tmp_path / "evil-dir"

    resp = await client.post(
        f"{API}/batch-export/start",
        json={
            "media_id": str(asset.id),
            "output_dir": str(evil_dir),
            "base_name": "../../evil",
            "presets": ["youtube_1080p"],
        },
        headers=auth_headers,
    )
    # Async job contract: 202 + job_id, poll until completed.
    assert resp.status_code == 202, resp.text
    assert not evil_dir.exists()
    assert not (tmp_path / "evil_youtube_1080p.mp4").exists()
    out_dir = Path(resp.json()["output_dir"]).resolve()
    assert out_dir.is_relative_to(media_root.resolve())
    import asyncio as _asyncio
    job = resp.json()
    for _ in range(100):
        if job["status"] in {"completed", "failed"}:
            break
        await _asyncio.sleep(0.2)
        job = (await client.get(f"{API}/batch-export/jobs/{job['job_id']}", headers=auth_headers)).json()
    assert job["status"] == "completed", job
    for result in job["results"]:
        assert Path(result["output_path"]).resolve().is_relative_to(out_dir)


# ------------------------------------------------------------- styles upload

async def test_styles_clone_rejects_bad_extension_and_content_type(client, auth_headers):
    resp = await client.post(
        f"{API}/clone",
        files={"reference_video": ("evil.sh", b"#!/bin/sh\nid\n", "video/mp4")},
        headers=auth_headers,
    )
    assert resp.status_code == 400, resp.text

    resp = await client.post(
        f"{API}/clone",
        files={"reference_video": ("ref.mp4", b"not a video", "text/plain")},
        headers=auth_headers,
    )
    assert resp.status_code == 400, resp.text


async def test_styles_clone_streams_with_size_cap_and_rejects_empty(
    client, auth_headers, monkeypatch
):
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE", 1024)
    resp = await client.post(
        f"{API}/clone",
        files={"reference_video": ("ref.mp4", b"\x00" * 4096, "video/mp4")},
        headers=auth_headers,
    )
    assert resp.status_code == 413, resp.text

    resp = await client.post(
        f"{API}/clone",
        files={"reference_video": ("ref.mp4", b"", "video/mp4")},
        headers=auth_headers,
    )
    assert resp.status_code == 400, resp.text


async def test_styles_clone_valid_reference_still_works(client, auth_headers, tmp_path):
    data = _make_video_bytes(tmp_path, seconds=3)
    resp = await client.post(
        f"{API}/clone",
        files={"reference_video": ("ref.mp4", data, "video/mp4")},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["generated_template_id"]
    assert resp.json()["duration_seconds"] > 0


# ------------------------------------------------------------ backup restore

def _craft_archive(backup_dir: Path, manifest: dict, entries: dict[str, bytes]) -> str:
    backup_dir.mkdir(parents=True, exist_ok=True)
    name = f"crafted_{uuid.uuid4().hex}.zip"
    manifest = dict(manifest)
    manifest["checksums"] = {
        arc: hashlib.sha256(data).hexdigest() for arc, data in entries.items()
    }
    with zipfile.ZipFile(backup_dir / name, "w") as zf:
        for arc, data in entries.items():
            zf.writestr(arc, data)
        zf.writestr("manifest.json", json.dumps(manifest))
    return name


def _manifest(project_id, user_id, media_assets=None):
    project = {"id": str(project_id), "name": "Crafted", "platform": "youtube"}
    if user_id is not None:
        project["user_id"] = str(user_id)
    return {
        "schema": "ai-video-director-backup-v3",
        "dump_scope": "project",
        "db_dump_file": "project_scoped_dump.json",
        "project": project,
        "timelines": [],
        "media_assets": media_assets or [],
    }


_DUMP = json.dumps({"scope": "project", "tables": {}}).encode()


async def test_backup_restore_requires_manifest_owner(
    db_session, test_user, test_project, tmp_path
):
    manager = DatabaseBackupManager(str(tmp_path / "backups"))
    name = _craft_archive(
        tmp_path / "backups",
        _manifest(test_project.id, user_id=None),  # owner omitted entirely
        {"project_scoped_dump.json": _DUMP},
    )
    with pytest.raises(HTTPException) as exc:
        await manager.restore_full_project(db_session, test_user.id, name)
    assert exc.value.status_code == 403

    name = _craft_archive(
        tmp_path / "backups",
        _manifest(test_project.id, user_id=uuid.uuid4()),  # someone else
        {"project_scoped_dump.json": _DUMP},
    )
    with pytest.raises(HTTPException) as exc:
        await manager.restore_full_project(db_session, test_user.id, name)
    assert exc.value.status_code == 403


async def test_backup_restore_rejects_foreign_storage_key(
    db_session, test_user, test_project, tmp_path
):
    # Victim media already in storage; crafted manifest (claiming the
    # caller as owner) tries to overwrite it via its storage_key.
    victim_key = f"projects/{uuid.uuid4()}/victim.mp4"
    get_storage_service().save(victim_key, io.BytesIO(b"victim-bytes"))
    asset_id = uuid.uuid4()
    media = [{
        "id": str(asset_id), "original_filename": "victim.mp4",
        "storage_key": victim_key, "archive_path": f"media/{victim_key}",
        "sha256": hashlib.sha256(b"attacker").hexdigest(),
        "mime_type": "video/mp4", "media_type": "video",
    }]
    manager = DatabaseBackupManager(str(tmp_path / "backups"))
    name = _craft_archive(
        tmp_path / "backups",
        _manifest(test_project.id, user_id=test_user.id, media_assets=media),
        {"project_scoped_dump.json": _DUMP, f"media/{victim_key}": b"attacker"},
    )
    with pytest.raises(HTTPException) as exc:
        await manager.restore_full_project(db_session, test_user.id, name)
    assert exc.value.status_code == 403
    stored = get_storage_service().open(victim_key)
    assert stored is not None and stored.read() == b"victim-bytes"

    # Traversal key under a fake own prefix is rejected too.
    media[0]["storage_key"] = f"projects/{test_project.id}/../../escape.mp4"
    media[0]["archive_path"] = f"media/{media[0]['storage_key']}"
    name = _craft_archive(
        tmp_path / "backups",
        _manifest(test_project.id, user_id=test_user.id, media_assets=media),
        {"project_scoped_dump.json": _DUMP,
         f"media/{media[0]['storage_key']}": b"attacker"},
    )
    with pytest.raises(HTTPException):
        await manager.restore_full_project(db_session, test_user.id, name)


async def test_backup_restore_rejects_legacy_key_claimed_by_other_user(
    db_session, test_user, test_project, tmp_path
):
    from app.core.security import get_password_hash
    from app.models import Project, User

    other = User(email=f"other-{uuid.uuid4().hex[:8]}@example.com",
                 hashed_password=get_password_hash("otherpassword"),
                 full_name="Other")
    db_session.add(other)
    await db_session.flush()
    other_project = Project(id=uuid.uuid4(), name="Other", user_id=other.id)
    db_session.add(other_project)
    await db_session.flush()
    db_session.add(MediaAsset(
        id=uuid.uuid4(), project_id=other_project.id,
        original_filename="clip.mp4", storage_key="media/clip.mp4",
        mime_type="video/mp4", checksum="x", media_type=MediaType.VIDEO,
        status=MediaStatus.READY, file_size=4,
    ))
    await db_session.commit()
    get_storage_service().save("media/clip.mp4", io.BytesIO(b"DATA"))

    media = [{
        "id": str(uuid.uuid4()), "original_filename": "clip.mp4",
        "storage_key": "media/clip.mp4", "archive_path": "media/media/clip.mp4",
        "sha256": "x", "mime_type": "video/mp4", "media_type": "video",
    }]
    manager = DatabaseBackupManager(str(tmp_path / "backups"))
    name = _craft_archive(
        tmp_path / "backups",
        _manifest(test_project.id, user_id=test_user.id, media_assets=media),
        {"project_scoped_dump.json": _DUMP, "media/media/clip.mp4": b"EVIL"},
    )
    with pytest.raises(HTTPException) as exc:
        await manager.restore_full_project(db_session, test_user.id, name)
    assert exc.value.status_code == 403
    stored = get_storage_service().open("media/clip.mp4")
    assert stored is not None and stored.read() == b"DATA"


async def test_backup_restore_zip_entry_size_caps(
    db_session, test_user, test_project, tmp_path, monkeypatch
):
    manager = DatabaseBackupManager(str(tmp_path / "backups"))
    # Media entry larger than the (tightened) per-entry cap: zip bomb guard.
    monkeypatch.setattr(backup_module, "MAX_MEDIA_ENTRY_BYTES", 1024)
    key = f"projects/{test_project.id}/{uuid.uuid4()}.mp4"
    media = [{
        "id": str(uuid.uuid4()), "original_filename": "big.mp4",
        "storage_key": key, "archive_path": f"media/{key}",
        "sha256": "x", "mime_type": "video/mp4", "media_type": "video",
    }]
    name = _craft_archive(
        tmp_path / "backups",
        _manifest(test_project.id, user_id=test_user.id, media_assets=media),
        {"project_scoped_dump.json": _DUMP, f"media/{key}": b"\x00" * 4096},
    )
    with pytest.raises(HTTPException) as exc:
        await manager.restore_full_project(db_session, test_user.id, name)
    assert exc.value.status_code == 400
    assert "size limit" in exc.value.detail

    # Oversized manifest is rejected before parsing trust is granted.
    monkeypatch.setattr(backup_module, "MAX_MANIFEST_BYTES", 64)
    name = _craft_archive(
        tmp_path / "backups",
        _manifest(test_project.id, user_id=test_user.id),
        {"project_scoped_dump.json": _DUMP},
    )
    with pytest.raises(HTTPException) as exc:
        await manager.restore_full_project(db_session, test_user.id, name)
    assert exc.value.status_code == 400


async def test_backup_restore_happy_path_still_works(
    db_session, test_user, test_project, tmp_path
):
    await _make_asset(db_session, test_project, tmp_path)
    manager = DatabaseBackupManager(str(tmp_path / "backups"))
    info = await manager.backup_project(db_session, test_project)
    result = await manager.restore_full_project(
        db_session, test_user.id, info["filename"], target_project=test_project
    )
    assert result["status"] == "restored"
    assert result["media_assets_restored"] == 1
    assert result["dump_applied"] is True


# ---------------------------------------------------------------- admin gate

_ADMIN_GATED = [
    ("get", "/admin/system/stats"),
    ("get", "/admin/system/metrics"),
    ("get", "/admin/system/metrics/prometheus"),
    ("get", "/admin/system/queues"),
    ("get", "/admin/system/deployment-check"),
    ("get", "/admin/system/eval"),
    ("get", "/admin/system/benchmark"),
    ("post", "/admin/system/recover"),
]


async def test_admin_system_endpoints_superuser_only(
    client, auth_headers, db_session, test_user
):
    for method, path in _ADMIN_GATED:
        unauth = await getattr(client, method)(f"{API}{path}")
        assert unauth.status_code == 401, (path, unauth.status_code)
        regular = await getattr(client, method)(f"{API}{path}", headers=auth_headers)
        assert regular.status_code == 403, (path, regular.status_code, regular.text)

    # Same token, now a superuser in the DB: cheap endpoints open up.
    test_user.is_superuser = True
    db_session.add(test_user)
    await db_session.commit()
    for path in ("/admin/system/stats", "/admin/system/metrics",
                 "/admin/system/queues", "/admin/system/deployment-check"):
        resp = await client.get(f"{API}{path}", headers=auth_headers)
        assert resp.status_code == 200, (path, resp.text)
