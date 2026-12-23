"""Team H load-hardening tests: bcrypt off-loop, clean DB errors, bounded
background work, render queue caps, SQLite pragmas, composite indexes."""
import asyncio
import importlib.util
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError

from app.api import auth as auth_api
from app.api import media as media_api
from app.api import projects as projects_api
from app.api import rendering as rendering_api
from app.core import database, security
from app.schemas import ProjectCreate, UserCreate
from app.services import batch_export_service

pytestmark = pytest.mark.asyncio


def _locked_error():
    return OperationalError(
        "INSERT INTO users (email, hashed_password) VALUES (?, ?)",
        ("a@b.c", "$2b$12$secret-hash"),
        Exception("database is locked"),
    )


# --- 1. bcrypt off the event loop / outside the transaction -----------------

async def test_bcrypt_async_runs_in_worker_thread(monkeypatch):
    seen = {}

    def fake_hash(password):
        seen["hash_thread"] = threading.get_ident()
        return "hashed"

    def fake_verify(plain, hashed):
        seen["verify_thread"] = threading.get_ident()
        return True

    monkeypatch.setattr(security, "get_password_hash", fake_hash)
    monkeypatch.setattr(security, "verify_password", fake_verify)
    main_thread = threading.get_ident()
    assert await security.get_password_hash_async("pw") == "hashed"
    assert await security.verify_password_async("pw", "hashed") is True
    assert seen["hash_thread"] != main_thread
    assert seen["verify_thread"] != main_thread


async def test_register_hashes_before_touching_db(monkeypatch):
    order = []

    async def fake_hash(password):
        order.append("hash")
        return "hashed"

    monkeypatch.setattr(auth_api, "get_password_hash_async", fake_hash)
    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(
        side_effect=lambda *a: order.append("db") or MagicMock(
            scalar_one_or_none=lambda: None
        )
    )
    user = await auth_api.register(
        UserCreate(email="New@Example.com", password="pw123456", full_name="N"),
        db=db,
    )
    assert order == ["hash", "db"]
    assert user.email == "new@example.com"
    assert user.hashed_password == "hashed"


async def test_login_unknown_user_verifies_against_dummy_hash(monkeypatch):
    seen = {}

    async def fake_verify(plain, hashed):
        seen["hashed"] = hashed
        return False

    monkeypatch.setattr(auth_api, "verify_password_async", fake_verify)
    db = AsyncMock()
    db.execute = AsyncMock(
        return_value=MagicMock(scalar_one_or_none=lambda: None)
    )
    with pytest.raises(HTTPException) as excinfo:
        await auth_api.login(
            response=MagicMock(), username="ghost@example.com",
            password="pw", db=db,
        )
    assert excinfo.value.status_code == 401
    assert seen["hashed"] == security.DUMMY_PASSWORD_HASH


# --- 2. Clean errors, DB locked/pool -> 503 + Retry-After --------------------

async def test_register_db_locked_is_clean_503(monkeypatch):
    monkeypatch.setattr(
        auth_api, "get_password_hash_async", AsyncMock(return_value="hashed")
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=_locked_error())
    with pytest.raises(HTTPException) as excinfo:
        await auth_api.register(
            UserCreate(email="a@b.c", password="pw123456", full_name="A"), db=db
        )
    exc = excinfo.value
    assert exc.status_code == 503
    assert exc.headers["Retry-After"] == "2"
    assert "locked" not in exc.detail
    assert "hashed_password" not in exc.detail
    assert "$2b$" not in exc.detail


async def test_project_create_db_locked_is_clean_503():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock(side_effect=_locked_error())
    with pytest.raises(HTTPException) as excinfo:
        await projects_api.create_project(
            ProjectCreate(name="P"), db=db,
            current_user=SimpleNamespace(id=uuid.uuid4()),
        )
    assert excinfo.value.status_code == 503
    assert excinfo.value.headers["Retry-After"] == "2"
    assert "locked" not in excinfo.value.detail


async def test_project_create_generic_error_is_clean_500():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock(side_effect=RuntimeError("boom-secret-detail"))
    with pytest.raises(HTTPException) as excinfo:
        await projects_api.create_project(
            ProjectCreate(name="P"), db=db,
            current_user=SimpleNamespace(id=uuid.uuid4()),
        )
    assert excinfo.value.status_code == 500
    assert excinfo.value.detail == "Internal server error"


async def test_db_error_mapping_pool_timeout():
    exc = database.db_error_http_exception(TimeoutError("pool exhausted"), "x")
    assert exc.status_code == 503
    assert exc.headers["Retry-After"] == "2"
    assert "pool" not in exc.detail


# --- 3. SQLite pragmas --------------------------------------------------------

async def test_sqlite_pragmas_applied():
    try:
        async with database.engine.connect() as conn:
            busy = (await conn.execute(text("PRAGMA busy_timeout"))).scalar_one()
            fk = (await conn.execute(text("PRAGMA foreign_keys"))).scalar_one()
    finally:
        # Close pooled aiosqlite threads so the test process can exit;
        # the pool reconnects on next use.
        await database.engine.dispose()
    assert busy == 30000
    assert fk == 1


# --- 4. Bounded background work / queue caps ----------------------------------

async def test_media_background_semaphores_bounded():
    assert media_api._PROXY_THUMBNAIL_SEMAPHORE._value >= 1
    assert media_api._ANALYSIS_SEMAPHORE._value >= 1
    assert 1 <= media_api._BACKGROUND_MAX_PENDING <= 1000


async def test_render_queue_per_user_cap_429(monkeypatch):
    monkeypatch.setattr(rendering_api, "_MAX_QUEUED_PER_USER", 2)
    db = AsyncMock()
    db.execute = AsyncMock(
        return_value=MagicMock(scalar_one=lambda: 2)
    )
    with pytest.raises(HTTPException) as excinfo:
        await rendering_api._enforce_render_queue_caps(db, uuid.uuid4())
    assert excinfo.value.status_code == 429
    assert excinfo.value.headers["Retry-After"] == "30"


async def test_render_queue_global_cap_503(monkeypatch):
    monkeypatch.setattr(rendering_api, "_MAX_QUEUE_DEPTH", 10)
    counts = iter([0, 10])
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=lambda *a: MagicMock(scalar_one=lambda: next(counts))
    )
    with pytest.raises(HTTPException) as excinfo:
        await rendering_api._enforce_render_queue_caps(db, uuid.uuid4())
    assert excinfo.value.status_code == 503
    assert excinfo.value.headers["Retry-After"] == "30"


async def test_sync_fallback_concurrency_and_pending_bound(monkeypatch):
    # Fallback bounds moved to app.workers.dispatch (rendering.py now
    # dispatches through it); pending overflow marks the job FAILED and
    # raises RenderDispatchError, which the API maps to 503.
    from app.core.config import settings
    from app.workers import dispatch as dispatch_mod
    from app.workers.dispatch import RenderDispatchError, dispatch_render_job

    monkeypatch.setattr(dispatch_mod, "_fallback_semaphore", asyncio.Semaphore(1))
    monkeypatch.setattr(settings, "RENDER_SYNC_FALLBACK_MAX_PENDING", 2)
    running = 0
    max_running = 0
    release = asyncio.Event()
    marked_failed = []

    async def job():
        nonlocal running, max_running
        running += 1
        max_running = max(max_running, running)
        await release.wait()
        running -= 1

    async def mark_failed(job_id):
        marked_failed.append(job_id)

    class _Task:
        def apply_async(self, args=None, retry=True):
            raise ConnectionError("broker down")

    async def dispatch_one():
        return await dispatch_render_job(
            task=_Task(),
            args=(),
            render_job_id=uuid.uuid4(),
            fallback_factory=lambda: job(),
            celery_enabled=True,
            sync_fallback=True,
            mark_failed=mark_failed,
        )

    assert await dispatch_one() == "sync_fallback"
    assert await dispatch_one() == "sync_fallback"
    overflow_id = uuid.uuid4()
    with pytest.raises(RenderDispatchError):
        await dispatch_render_job(
            task=_Task(),
            args=(),
            render_job_id=overflow_id,
            fallback_factory=lambda: job(),
            celery_enabled=True,
            sync_fallback=True,
            mark_failed=mark_failed,
        )
    assert marked_failed == [overflow_id]  # FAILED, never orphaned QUEUED
    await asyncio.sleep(0.05)
    assert max_running == 1
    release.set()
    await asyncio.gather(*list(dispatch_mod._fallback_tasks))


async def test_batch_export_ffmpeg_concurrency_bound(monkeypatch, tmp_path):
    monkeypatch.setattr(
        batch_export_service, "_FFMPEG_SEMAPHORE", asyncio.Semaphore(1)
    )
    running = 0
    max_running = 0

    class FakeProc:
        returncode = 0

        async def communicate(self):
            nonlocal running, max_running
            running += 1
            max_running = max(max_running, running)
            await asyncio.sleep(0.02)
            running -= 1
            return b"", b""

    async def fake_exec(*cmd, **kwargs):
        return FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    svc = batch_export_service.BatchExportService()
    results = await svc.batch_export(
        "in.mp4", str(tmp_path), ["youtube_1080p", "instagram_reels", "youtube_720p"]
    )
    assert len(results) == 3
    assert max_running == 1


async def test_batch_export_presets_capped(client, auth_headers):
    resp = await client.post(
        "/api/v1/batch-export/start",
        json={"presets": ["youtube_1080p"] * 11},
        headers=auth_headers,
    )
    assert resp.status_code == 422


# --- 5. Media list order + composite index migration --------------------------

async def test_media_list_ordered_newest_first(
    client, auth_headers, db_session, test_project
):
    from datetime import datetime, timedelta, timezone

    from app.models.media import MediaAsset, MediaStatus, MediaType

    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(3):
        db_session.add(MediaAsset(
            id=uuid.uuid4(), project_id=test_project.id,
            original_filename=f"v{i}.mp4", storage_key=f"media/v{i}.mp4",
            mime_type="video/mp4", checksum=f"c{i}", media_type=MediaType.VIDEO,
            status=MediaStatus.READY, file_size=1,
            created_at=base + timedelta(days=i),
        ))
    await db_session.commit()
    resp = await client.get(
        f"/api/v1/projects/{test_project.id}/media", headers=auth_headers
    )
    assert resp.status_code == 200
    names = [a["original_filename"] for a in resp.json()["media_assets"]]
    assert names == ["v2.mp4", "v1.mp4", "v0.mp4"]


def _load_migration():
    path = (
        Path(__file__).parent.parent
        / "alembic/versions/d4e5f6a7b8c9_composite_indexes_load_hardening.py"
    )
    spec = importlib.util.spec_from_file_location("load_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_composite_index_migration_up_down(tmp_path, monkeypatch):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = _load_migration()
    assert migration.down_revision == "c4e8a2f91d07"
    engine = create_engine(f"sqlite:///{tmp_path / 'mig.sqlite'}")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE projects (id VARCHAR PRIMARY KEY, user_id VARCHAR,"
            " created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE media_assets (id VARCHAR PRIMARY KEY,"
            " project_id VARCHAR, created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE render_jobs (id VARCHAR PRIMARY KEY,"
            " project_id VARCHAR, timeline_id VARCHAR, preset_id VARCHAR,"
            " status VARCHAR, created_at DATETIME)"
        ))
        for name, table, cols in migration.DROP_INDEXES:
            conn.execute(text(
                f"CREATE INDEX {name} ON {table} ({', '.join(cols)})"
            ))
        monkeypatch.setattr(
            migration, "op", Operations(MigrationContext.configure(conn))
        )
        monkeypatch.setattr(
            migration, "context",
            SimpleNamespace(is_offline_mode=lambda: False),
        )
        migration.upgrade()
        names = {
            ix["name"]
            for table in ("projects", "media_assets", "render_jobs")
            for ix in inspect(conn).get_indexes(table)
        }
        assert "ix_projects_user_created" in names
        assert "ix_media_assets_project_created" in names
        assert "ix_render_jobs_project_status_created" in names
        assert "ix_render_jobs_project" not in names
        assert "ix_projects_user_id" not in names
        # Idempotent re-run (inspector-guarded).
        migration.upgrade()
        migration.downgrade()
        names = {
            ix["name"]
            for table in ("projects", "media_assets", "render_jobs")
            for ix in inspect(conn).get_indexes(table)
        }
        assert "ix_projects_user_created" not in names
        assert "ix_projects_user_id" in names
        assert "ix_render_jobs_project" in names
    engine.dispose()


async def test_composite_index_migration_offline_emits_ddl(monkeypatch):
    migration = _load_migration()
    calls = []
    fake_op = SimpleNamespace(
        create_index=lambda *a, **k: calls.append(("create", a[0])),
        drop_index=lambda *a, **k: calls.append(("drop", a[0])),
    )
    monkeypatch.setattr(migration, "op", fake_op)
    monkeypatch.setattr(
        migration, "context", SimpleNamespace(is_offline_mode=lambda: True)
    )
    migration.upgrade()
    assert ("create", "ix_projects_user_created") in calls
    assert ("create", "ix_render_jobs_project_status_created") in calls
    assert ("drop", "ix_render_jobs_project") in calls
