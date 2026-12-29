"""Root-cause backend audit regression tests.

Each test maps to an audit finding (H-*/M-*/L-*/S-*) and fails on the
pre-fix code: free billing upgrade, WS revocation bypass, S3 per-request
500s, chunk RAM buffering, backup RAM/partial archives, public prod
docs/metrics/health, empty/fake uploads, orphan files, wedged
idempotency, error leaks, config gaps, missing password flows,
review-password-in-query, plugin hook for any user, unbounded
pagination.
"""

from __future__ import annotations

import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

API = "/api/v1"
PNG_1PX = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


async def _register_login(client, email="rc@example.com", password="password123"):
    r = await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "full_name": "RC"},
    )
    assert r.status_code == 201, r.text
    login = await client.post(
        f"{API}/auth/login", data={"username": email, "password": password}
    )
    assert login.status_code == 200, login.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {login.json()['access_token']}"}, login.json()["access_token"]


# ---------------------------------------------------------------- H-2 billing
async def test_billing_paid_plan_not_free_upgrade(client):
    headers, _ = await _register_login(client)
    sub = await client.post(f"{API}/billing/subscribe", json={"plan": "enterprise"}, headers=headers)
    assert sub.status_code == 501
    plan = await client.get(f"{API}/billing/plan", headers=headers)
    assert plan.json()["plan"] == "self-hosted"
    usage = await client.get(f"{API}/billing/usage", headers=headers)
    assert usage.json()["limits_enforced"] is False  # honest, not implied


async def test_billing_superuser_can_comp_paid_plan(client, db_session, test_user, auth_headers):
    test_user.is_superuser = True
    await db_session.commit()
    sub = await client.post(f"{API}/billing/subscribe", json={"plan": "pro"}, headers=auth_headers)
    assert sub.status_code == 200, sub.text
    assert sub.json()["plan"] == "pro"


# ---------------------------------------------------------------- H-1 websocket
class _FakeWS:
    def __init__(self, token=None, messages=()):
        self.headers = {"authorization": f"Bearer {token}"} if token else {}
        self.cookies = {}
        self.sent = []
        self.closed = None
        self._messages = list(messages)

    async def accept(self):
        pass

    async def send_json(self, data):
        self.sent.append(data)

    async def receive_text(self):
        from fastapi import WebSocketDisconnect

        if self._messages:
            return self._messages.pop(0)
        raise WebSocketDisconnect()

    async def close(self, code=1000):
        self.closed = code


async def test_ws_revoked_token_rejected(client, test_project, db_session):
    from app.api.collaboration import project_collaboration_ws
    from app.core.security import revoke_token

    headers, token = await _register_login(client, "ws@example.com")
    # Make the new user owner of a project via API, then logout-revoke.
    proj = await client.post(f"{API}/projects", json={"name": "WS"}, headers=headers)
    pid = proj.json()["id"]
    await revoke_token(token)
    ws = _FakeWS(token)
    await project_collaboration_ws(ws, pid)
    assert ws.closed == 4401


async def test_ws_query_token_not_accepted_and_spoof_dropped(client):
    from app.api.collaboration import hub, project_collaboration_ws

    headers, token = await _register_login(client, "ws2@example.com")
    proj = await client.post(f"{API}/projects", json={"name": "WS2"}, headers=headers)
    pid = proj.json()["id"]
    # No header/cookie (query token no longer exists as a parameter).
    ws = _FakeWS(None)
    await project_collaboration_ws(ws, pid)
    assert ws.closed == 4401
    # Valid auth: spoofed server event + oversized type are dropped,
    # legitimate lock event is broadcast with server-stamped identity.
    ws2 = _FakeWS(token, messages=[
        json.dumps({"type": "presence", "online_peers": 999}),
        json.dumps({"type": "lock", "locked": True, "user_id": "spoofed"}),
    ])
    await project_collaboration_ws(ws2, pid)
    locks = [m for m in ws2.sent if m.get("type") == "lock"]
    assert locks and locks[0]["user_id"] != "spoofed"
    assert not any(m.get("online_peers") == 999 for m in ws2.sent)
    assert hub.peer_count(pid) == 0


async def test_ws_inactive_user_rejected(client, db_session):
    from app.api.collaboration import project_collaboration_ws
    from app.models import User

    headers, token = await _register_login(client, "ws3@example.com")
    proj = await client.post(f"{API}/projects", json={"name": "WS3"}, headers=headers)
    user = (await db_session.execute(
        select(User).where(User.email == "ws3@example.com"))).scalar_one()
    user.is_active = False
    await db_session.commit()
    ws = _FakeWS(token)
    await project_collaboration_ws(ws, proj.json()["id"])
    assert ws.closed == 4401


# ---------------------------------------------------------------- M-2 uploads
async def test_empty_and_fake_upload_rejected_real_png_accepted(client, auth_headers, test_project):
    base = f"{API}/projects/{test_project.id}/media"
    empty = await client.post(base, files={"file": ("empty.mp4", b"", "video/mp4")},
                              headers=auth_headers)
    assert empty.status_code == 400, empty.text
    fake = await client.post(
        base, files={"file": ("fake.mp4", b"hello not a video", "video/mp4")},
        headers=auth_headers)
    assert fake.status_code == 400, fake.text
    # Declared MIME lies (video/mp4) but bytes are PNG named .png:
    # server-detected MIME wins.
    ok = await client.post(
        base, files={"file": ("pic.png", PNG_1PX, "application/octet-stream")},
        headers=auth_headers)
    assert ok.status_code == 201, ok.text
    assert ok.json()["mime_type"] == "image/png"


async def test_chunked_complete_fake_media_rejected(client, auth_headers, test_project):
    base = f"{API}/projects/{test_project.id}/media"
    data = b"not a real mp4 at all........"
    init = await client.post(f"{base}/uploads", json={
        "filename": "fake.mp4", "content_type": "video/mp4", "total_size": len(data)},
        headers=auth_headers)
    assert init.status_code == 201, init.text
    uid = init.json()["upload_id"]
    put = await client.put(f"{base}/uploads/{uid}/chunk?offset=0",
                           content=data, headers=auth_headers)
    assert put.status_code == 200
    complete = await client.post(f"{base}/uploads/{uid}/complete", json={},
                                 headers=auth_headers)
    assert complete.status_code == 400, complete.text


def test_sniff_media_mime():
    from app.api.media import sniff_media_mime

    assert sniff_media_mime(b"\x00\x00\x00\x18ftypmp42", ".mp4") == "video/mp4"
    assert sniff_media_mime(b"hello world hello", ".mp4") is None
    assert sniff_media_mime(PNG_1PX, ".png") == "image/png"
    assert sniff_media_mime(PNG_1PX, ".mp4") is None
    assert sniff_media_mime(b"ID3\x03\x00\x00\x00", ".mp3") == "audio/mpeg"


# ---------------------------------------------------------------- H-3/M-7 config
def test_config_hardening(monkeypatch):
    from app.core.config import Settings

    base = {"SECRET_KEY": "x" * 48}
    with pytest.raises(ValueError, match="not supported"):
        Settings(ENVIRONMENT="test", STORAGE_PROVIDER="s3", **base)
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(ENVIRONMENT="staging", SECRET_KEY="short",
                 DATABASE_URL="postgresql+asyncpg://u:p@h/db")
    with pytest.raises(ValueError, match="Wildcard CORS"):
        Settings(ENVIRONMENT="staging", BACKEND_CORS_ORIGINS="*",
                 DATABASE_URL="postgresql+asyncpg://u:p@h/db", **base)
    prod = {
        "ENVIRONMENT": "production",
        "DATABASE_URL": "postgresql+asyncpg://director:strongpw@db/app",
        "DATABASE_URL_SYNC": "postgresql://director:strongpw@db/app",
        "BACKEND_CORS_ORIGINS": "https://app.example.com",
        **base,
    }
    with pytest.raises(ValueError, match="RENDER_SYNC_FALLBACK"):
        Settings(REDIS_URL="redis://:pw@redis:6379/0",
                 RENDER_SYNC_FALLBACK=True, **prod)
    with pytest.raises(ValueError, match="REDIS_URL"):
        Settings(REDIS_URL="redis://redis:6379/0", RENDER_SYNC_FALLBACK=False, **prod)
    monkeypatch.delenv("RENDER_SYNC_FALLBACK", raising=False)
    ok = Settings(REDIS_URL="redis://:pw@redis:6379/0", **prod)
    assert ok.RENDER_SYNC_FALLBACK is False  # safe default, prod-valid
    with pytest.raises(ValueError):
        Settings(ENVIRONMENT="test", ACCESS_TOKEN_EXPIRE_MINUTES=0, **base)
    with pytest.raises(ValueError):
        Settings(ENVIRONMENT="test", MAX_UPLOAD_SIZE=10, **base)
    with pytest.raises(ValueError):
        Settings(ENVIRONMENT="test", PERCEPTION_MAX_FRAMES=0, **base)


def test_storage_factory_s3_fail_fast(monkeypatch):
    from app.services import storage

    monkeypatch.setenv("STORAGE_PROVIDER", "s3")
    with pytest.raises(RuntimeError, match="not supported"):
        storage.get_storage_service()


# ---------------------------------------------------------------- M-1 prod guards
async def test_metrics_and_health_minimal_in_prod_like(client, monkeypatch):
    import app.main as main_module

    monkeypatch.setattr(main_module, "_PROD_LIKE", True)
    resp = await client.get("/metrics")
    assert resp.status_code == 401
    health = await client.get("/health")
    assert health.status_code == 200
    assert set(health.json().keys()) == {"status"}


def test_error_detail_sanitize():
    from app.main import _sanitize_detail

    assert _sanitize_detail(500, "psycopg2 error at /home/x/db") == "Internal server error."
    assert "/home/" not in _sanitize_detail(400, "missing /home/user/file.mp4")
    assert _sanitize_detail(501, "transcription_unavailable: x") == "transcription_unavailable: x"
    assert _sanitize_detail(404, "Project not found") == "Project not found"


async def test_global_body_cap(client, auth_headers):
    big = {"name": "x" * (11 * 1024 * 1024)}
    resp = await client.post(f"{API}/projects", json=big, headers=auth_headers)
    assert resp.status_code == 413


# ---------------------------------------------------------------- M-4 idempotency
async def test_idempotency_stale_claim_reclaimed_and_purge(db_session, test_user):
    from app.core.idempotency import claim_or_replay, purge_expired_claims, request_fingerprint
    from app.models.reliability import IdempotencyKey

    stale = IdempotencyKey(
        user_id=test_user.id, endpoint="test.ep", key="k1",
        request_hash=request_fingerprint({"a": 1}), status="in_progress",
        created_at=datetime.now(UTC) - timedelta(hours=1),
        updated_at=datetime.now(UTC) - timedelta(hours=1),
    )
    old_done = IdempotencyKey(
        user_id=test_user.id, endpoint="test.ep", key="k2",
        request_hash="x", status="completed", response_json={},
        created_at=datetime.now(UTC) - timedelta(days=2),
        updated_at=datetime.now(UTC) - timedelta(days=2),
    )
    db_session.add_all([stale, old_done])
    await db_session.commit()

    replay = await claim_or_replay(
        db_session, user_id=test_user.id, endpoint="test.ep", key="k1",
        fingerprint=request_fingerprint({"a": 1}))
    assert replay is None  # reclaimed, caller executes
    removed = await purge_expired_claims(db_session)
    assert removed >= 1  # old completed row purged


# ---------------------------------------------------------------- M-5 chunk sweep
async def test_chunked_stale_sweep(client, auth_headers, test_project):
    from app.services import chunked_upload
    from app.services.storage import LocalStorageService

    base = f"{API}/projects/{test_project.id}/media"
    init = await client.post(f"{base}/uploads", json={
        "filename": "a.mp4", "content_type": "video/mp4", "total_size": 100},
        headers=auth_headers)
    uid = init.json()["upload_id"]
    part, meta = chunked_upload._paths(test_project.id, uid)
    data = json.loads(meta.read_text())
    data["created_at"] = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    meta.write_text(json.dumps(data))
    removed = chunked_upload.cleanup_stale_uploads(force=True)
    assert removed >= 1
    assert not part.exists() and not meta.exists()
    assert isinstance(LocalStorageService(), LocalStorageService)


# ---------------------------------------------------------------- H-5/M-3 backup
async def test_backup_unique_names_no_path_and_retention(
    client, auth_headers, test_project, db_session, tmp_path, monkeypatch
):
    from app.core import backup as backup_module
    from app.core.backup import DatabaseBackupManager
    from app.models.media import MediaAsset, MediaStatus, MediaType
    from app.services.storage import LocalStorageService

    storage = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(backup_module, "get_storage_service", lambda: storage)
    key = f"projects/{test_project.id}/clip.mp4"
    storage.save(key, io.BytesIO(b"\x00\x00\x00\x18ftypmp42" + b"x" * 100))
    db_session.add(MediaAsset(
        id=uuid.uuid4(), project_id=test_project.id, original_filename="clip.mp4",
        storage_key=key, mime_type="video/mp4", checksum="c",
        media_type=MediaType.VIDEO, status=MediaStatus.READY, file_size=112))
    await db_session.commit()

    mgr = DatabaseBackupManager(backup_dir=str(tmp_path / "backups"))
    first = await mgr.backup_project(db_session, test_project)
    second = await mgr.backup_project(db_session, test_project)
    assert first["filename"] != second["filename"]  # same-second safe
    assert "path" not in first  # no absolute server path leak
    assert len(mgr.list_backups(test_project.id)) == 2

    # Missing media: fails before opening archive, no partial listed.
    storage.delete(key)
    with pytest.raises(Exception):
        await mgr.backup_project(db_session, test_project)
    assert len(mgr.list_backups(test_project.id)) == 2
    assert not list((tmp_path / "backups").glob("*.partial"))


def test_restore_denylist_covers_account_tables():
    from app.core.backup import _RESTORE_DENYLIST

    assert {"users", "user_preferences", "organizations"} <= _RESTORE_DENYLIST


# ---------------------------------------------------------------- M-9 password flows
async def test_change_password_revokes_sessions(client):
    headers, _ = await _register_login(client, "chg@example.com")
    wrong = await client.post(f"{API}/auth/change-password", json={
        "current_password": "nope-nope", "new_password": "newpassword123"}, headers=headers)
    assert wrong.status_code == 401
    ok = await client.post(f"{API}/auth/change-password", json={
        "current_password": "password123", "new_password": "newpassword123"}, headers=headers)
    assert ok.status_code == 200, ok.text
    me = await client.get(f"{API}/auth/me", headers=headers)
    assert me.status_code == 401  # old session dead
    relogin = await client.post(f"{API}/auth/login", data={
        "username": "chg@example.com", "password": "newpassword123"})
    assert relogin.status_code == 200


async def test_password_reset_flow_and_replay_rejected(client):
    headers, _ = await _register_login(client, "rst@example.com")
    req = await client.post(f"{API}/auth/password-reset/request",
                            json={"email": "rst@example.com"})
    assert req.status_code == 202, req.text
    token = req.json()["reset_token"]
    # Unknown email: same shape, no token.
    req2 = await client.post(f"{API}/auth/password-reset/request",
                             json={"email": "ghost@example.com"})
    assert req2.status_code == 202 and "reset_token" not in req2.json()
    confirm = await client.post(f"{API}/auth/password-reset/confirm", json={
        "email": "rst@example.com", "token": token, "new_password": "resetpassword1"})
    assert confirm.status_code == 200, confirm.text
    me = await client.get(f"{API}/auth/me", headers=headers)
    assert me.status_code == 401
    replay = await client.post(f"{API}/auth/password-reset/confirm", json={
        "email": "rst@example.com", "token": token, "new_password": "anotherpass123"})
    assert replay.status_code == 400  # single-use via password fingerprint


async def test_delete_account_requires_password_and_erases(client):
    headers, _ = await _register_login(client, "del@example.com")
    bad = await client.request("DELETE", f"{API}/privacy/account",
                               json={"password": "wrong-password"}, headers=headers)
    assert bad.status_code == 401
    ok = await client.request("DELETE", f"{API}/privacy/account",
                              json={"password": "password123"}, headers=headers)
    assert ok.status_code == 200, ok.text
    me = await client.get(f"{API}/auth/me", headers=headers)
    assert me.status_code == 401


async def test_register_password_over_72_bytes_rejected(client):
    resp = await client.post(f"{API}/auth/register", json={
        "email": "long@example.com", "password": "a" * 73})
    assert resp.status_code == 422


# ---------------------------------------------------------------- M-10 review/plugin
async def test_review_password_query_string_not_accepted(client, auth_headers, test_project):
    create = await client.post(
        f"{API}/collaboration/projects/{test_project.id}/review-links",
        json={"password": "secret123", "expires_in_hours": 24}, headers=auth_headers)
    assert create.status_code == 201, create.text
    token = create.json()["token"]
    via_query = await client.get(
        f"{API}/collaboration/review/{token}?password=secret123")
    assert via_query.status_code == 401
    via_header = await client.get(
        f"{API}/collaboration/review/{token}",
        headers={"X-Review-Password": "secret123"})
    assert via_header.status_code == 200


async def test_plugin_hook_superuser_only(client, auth_headers):
    resp = await client.post(f"{API}/plugins/hook/on_export_start", headers=auth_headers)
    assert resp.status_code == 403


# ---------------------------------------------------------------- L-3/L-4
async def test_pagination_bounds(client, auth_headers, test_media):
    resp = await client.get(
        f"{API}/analysis/media/{test_media.id}/shots?skip=-1&limit=100000",
        headers=auth_headers)
    assert resp.status_code == 422
    resp2 = await client.get(f"{API}/templates/catalog?limit=0", headers=auth_headers)
    assert resp2.status_code == 422


async def test_signed_url_other_user_is_404(client, test_media):
    headers, _ = await _register_login(client, "other@example.com")
    resp = await client.get(f"{API}/media/{test_media.id}/signed-url", headers=headers)
    assert resp.status_code == 404


async def test_delete_media_removes_derivatives(
    client, auth_headers, test_project, db_session, tmp_path, monkeypatch
):
    from app.api import media as media_api
    from app.models.media import MediaAsset, MediaStatus, MediaType
    from app.services.storage import LocalStorageService

    storage = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(media_api, "get_storage_service", lambda: storage)
    asset_id = uuid.uuid4()
    keys = [
        f"projects/{test_project.id}/clip.mp4",
        f"projects/{test_project.id}/proxy/{asset_id}_proxy.mp4",
        f"projects/{test_project.id}/thumbnails/{asset_id}.jpg",
        f"projects/{test_project.id}/waveforms/{asset_id}.json",
    ]
    for key in keys:
        storage.save(key, io.BytesIO(b"x"))
    db_session.add(MediaAsset(
        id=asset_id, project_id=test_project.id, original_filename="clip.mp4",
        storage_key=keys[0], mime_type="video/mp4", checksum="c",
        media_type=MediaType.VIDEO, status=MediaStatus.READY, file_size=1))
    await db_session.commit()
    resp = await client.delete(f"{API}/media/{asset_id}", headers=auth_headers)
    assert resp.status_code == 204, resp.text
    assert all(not storage.exists(k) for k in keys)


# ---------------------------------------------------------------- L-7/L-8
async def test_admin_stats_global_counts(client, db_session, test_user, auth_headers, test_project):
    test_user.is_superuser = True
    await db_session.commit()
    await _register_login(client, "second@example.com")
    resp = await client.get(f"{API}/admin/system/stats", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["user_count"] >= 2
    assert resp.json()["project_count"] >= 1


async def test_demo_seed_refuses_default_password_in_prod(db_session, monkeypatch):
    from app.core.config import settings
    from app.services.demo_seed import DemoSeedError, seed_demo_project

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.delenv("DEMO_USER_PASSWORD", raising=False)
    with pytest.raises(DemoSeedError, match="explicit"):
        await seed_demo_project(db_session)
