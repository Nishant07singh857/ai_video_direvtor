"""Architecture P0 + config-drift hardening (Team J).

Covers: render dispatch never orphans QUEUED jobs, Celery acks/beat/
dead-letter config, failed tasks raise, bounded cleanup, autosave
only-recent + bounded versions, detail=str(e) leak ban in ai_director /
templates, placeholder-secret rejection, .env.example <-> Settings <->
prod-compose parity, transcription default, Redis auth/persistence.
"""

import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SERVICES = ("api", "worker-render", "worker-ai", "worker-maintenance")


def _compose() -> dict:
    return yaml.safe_load((REPO_ROOT / "docker-compose.prod.yml").read_text())


def _env_keys(service: dict) -> dict[str, str]:
    env = {}
    for item in service.get("environment") or []:
        key, _, value = str(item).partition("=")
        env[key] = value
    return env


# ---------------------------------------------------------------- Celery ---

def test_celery_reliability_config():
    from app.workers import DEAD_LETTER_QUEUE, celery_app

    conf = celery_app.conf
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.task_publish_retry is False
    # Visibility timeout must exceed the hard time limit or a running
    # render is redelivered to a second worker.
    assert conf.broker_transport_options["visibility_timeout"] > conf.task_time_limit
    queue_names = {q.name for q in conf.task_queues}
    assert {"render_gpu", "ai_analysis", "maintenance", DEAD_LETTER_QUEUE} <= queue_names
    assert conf.task_routes["app.workers.render_tasks.dead_letter_sink"]["queue"] == (
        DEAD_LETTER_QUEUE
    )


def test_beat_schedule_covers_periodic_tasks():
    from app.workers import celery_app

    schedule = celery_app.conf.beat_schedule
    tasks = {entry["task"] for entry in schedule.values()}
    assert "app.workers.render_tasks.cleanup_old_renders" in tasks
    assert "app.workers.maintenance_tasks.autosave_timelines" in tasks
    for entry in schedule.values():
        assert entry["options"]["queue"] == "maintenance"


def test_dead_letter_sink_records():
    from app.workers.render_tasks import dead_letter_sink

    result = dead_letter_sink.run({"task_name": "x.y", "error": "boom"})
    assert result == {"recorded": True, "task_name": "x.y"}


# -------------------------------------------------------------- Dispatch ---

class _FakeTask:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def apply_async(self, args=None, retry=True):
        self.calls.append((args, retry))
        if self.fail:
            raise ConnectionError("broker down")


async def test_dispatch_broker_failure_marks_job_failed_not_orphaned():
    from app.workers.dispatch import RenderDispatchError, dispatch_render_job

    job_id = uuid.uuid4()
    marked = []

    async def mark_failed(jid):
        marked.append(jid)

    with pytest.raises(RenderDispatchError):
        await dispatch_render_job(
            task=_FakeTask(fail=True),
            args=("t", str(job_id)),
            render_job_id=job_id,
            celery_enabled=True,
            sync_fallback=False,
            mark_failed=mark_failed,
        )
    assert marked == [job_id]


async def test_dispatch_celery_disabled_no_fallback_marks_failed():
    from app.workers.dispatch import RenderDispatchError, dispatch_render_job

    job_id = uuid.uuid4()
    marked = []

    async def mark_failed(jid):
        marked.append(jid)

    with pytest.raises(RenderDispatchError):
        await dispatch_render_job(
            task=_FakeTask(),
            args=(),
            render_job_id=job_id,
            celery_enabled=False,
            sync_fallback=False,
            mark_failed=mark_failed,
        )
    assert marked == [job_id]


async def test_dispatch_success_queues_without_broker_retry():
    from app.workers.dispatch import dispatch_render_job

    task = _FakeTask()
    result = await dispatch_render_job(
        task=task,
        args=("a", "b"),
        render_job_id=uuid.uuid4(),
        celery_enabled=True,
        sync_fallback=False,
    )
    assert result == "queued"
    assert task.calls == [(["a", "b"], False)]


async def test_dispatch_sync_fallback_is_tracked_and_reported_honestly():
    from app.workers.dispatch import dispatch_render_job

    ran = asyncio.Event()

    async def fallback():
        ran.set()

    result = await dispatch_render_job(
        task=_FakeTask(fail=True),
        args=(),
        render_job_id=uuid.uuid4(),
        fallback_factory=lambda: fallback(),
        celery_enabled=True,
        sync_fallback=True,
    )
    assert result == "sync_fallback"  # never claims "queued"
    await asyncio.wait_for(ran.wait(), timeout=2)


async def test_preview_api_broker_failure_503_and_job_failed_not_orphaned(
    client, auth_headers, test_project, test_timeline, db_session, monkeypatch
):
    # End-to-end wiring: rendering.py dispatches through dispatch.py, so a
    # broker failure with sync fallback off is 503 and the committed job
    # row is FAILED, not orphaned QUEUED.
    from sqlalchemy import select

    from app.core.config import settings
    from app.models import RenderJob, RenderJobStatus
    from app.workers import render_tasks

    monkeypatch.setattr(settings, "CELERY_ENABLED", True)
    monkeypatch.setattr(settings, "RENDER_SYNC_FALLBACK", False)
    monkeypatch.setattr(render_tasks, "render_preview_job", _FakeTask(fail=True))

    from app.models import RenderPreset, RenderPresetPlatform

    db_session.add(
        RenderPreset(
            name="Preview (Fast)",
            platform=RenderPresetPlatform.GENERIC,
            width=640, height=360, fps=30,
            video_codec="libx264", video_bitrate="1M", crf=28,
            preset="ultrafast", audio_codec="aac", audio_bitrate="128k",
            pixel_format="yuv420p", container="mp4", is_default=True,
        )
    )
    await db_session.commit()

    resp = await client.post(
        f"/api/v1/rendering/projects/{test_project.id}"
        f"/timelines/{test_timeline.id}/preview",
        headers=auth_headers,
    )
    assert resp.status_code == 503, resp.text
    assert resp.headers.get("retry-after") == "30"

    jobs = (
        await db_session.execute(
            select(RenderJob).where(RenderJob.project_id == test_project.id)
        )
    ).scalars().all()
    assert len(jobs) == 1
    assert jobs[0].status == RenderJobStatus.FAILED


# ------------------------------------------------------- Task failure ------

async def test_failed_preview_task_raises_and_marks_failed(monkeypatch):
    from app.workers import render_tasks

    marked = []

    async def fake_mark(job_id, error):
        marked.append((job_id, error))

    class FakePreview:
        async def execute_preview_render(self, job_id):
            return SimpleNamespace(success=False, error="ffmpeg exploded", render_job=None)

    monkeypatch.setattr(render_tasks, "get_preview_service", lambda: FakePreview())
    monkeypatch.setattr(render_tasks, "_mark_job_failed", fake_mark)
    job_id = uuid.uuid4()
    with pytest.raises(render_tasks.RenderTaskFailed):
        await render_tasks._render_preview_job_async(uuid.uuid4(), job_id)
    assert marked == [(job_id, "ffmpeg exploded")]


async def test_export_task_exception_reraises_and_marks_failed(monkeypatch):
    from app.workers import render_tasks

    marked = []

    async def fake_mark(job_id, error):
        marked.append((job_id, error))

    class FakeExport:
        async def execute_export_render(self, job_id):
            raise RuntimeError("disk full")

    monkeypatch.setattr(render_tasks, "get_export_service", lambda: FakeExport())
    monkeypatch.setattr(render_tasks, "_mark_job_failed", fake_mark)
    job_id = uuid.uuid4()
    with pytest.raises(RuntimeError, match="disk full"):
        await render_tasks._render_export_job_async(uuid.uuid4(), job_id, uuid.uuid4())
    assert marked == [(job_id, "disk full")]


async def test_cleanup_old_renders_bounded_and_counts_rows(db_session, monkeypatch):
    from app.models import Project, RenderJob, RenderJobStatus, RenderJobType, User
    from app.workers import render_tasks

    user = User(email=f"cleanup-{uuid.uuid4()}@example.com", hashed_password="x")
    db_session.add(user)
    await db_session.flush()
    project = Project(user_id=user.id, name="cleanup")
    db_session.add(project)
    await db_session.flush()
    old = datetime.now(UTC) - timedelta(days=90)
    for key in ("renders/a.mp4", None):
        db_session.add(
            RenderJob(
                project_id=project.id,
                job_type=RenderJobType.EXPORT,
                status=RenderJobStatus.FAILED,
                output_storage_key=key,
                created_at=old,
                updated_at=old,
            )
        )
    await db_session.commit()

    class FakeStorage:
        def get_path(self, key):
            return f"/nonexistent/{key}"

        def delete(self, key):
            return True

    monkeypatch.setattr(render_tasks, "get_storage_service", lambda: FakeStorage())
    # Bounded: one row per run even though two are eligible.
    first = await render_tasks._cleanup_old_renders_async(days=30, batch_size=1)
    assert first["deleted_jobs"] == 1
    second = await render_tasks._cleanup_old_renders_async(days=30, batch_size=10)
    # deleted_jobs counts rows, not only rows that had a file.
    assert second["deleted_jobs"] == 1
    assert first["deleted_files"] + second["deleted_files"] == 1


# -------------------------------------------------------------- Autosave ---

def test_prune_versions_bounds_autosaves_and_total():
    from app.services.autosave_service import (
        MAX_AUTOSAVES,
        MAX_TOTAL_VERSIONS,
        prune_versions,
    )

    versions = [
        {"version_id": f"m{i}", "is_autosave": False} for i in range(40)
    ] + [{"version_id": f"a{i}", "is_autosave": True} for i in range(40)]
    pruned = prune_versions(versions)
    assert len(pruned) <= MAX_TOTAL_VERSIONS
    assert sum(1 for v in pruned if v["is_autosave"]) <= MAX_AUTOSAVES
    # Newest survive.
    assert pruned[-1]["version_id"] == "a39"


async def test_autosave_only_recent_and_no_duplicate_snapshot(test_engine, db_session):
    from app.models import Project, Timeline, TimelineStatus, User
    from app.services.autosave_service import AutosaveService
    from app.services.version_store import unpack_project_versions

    user = User(email=f"autosave-{uuid.uuid4()}@example.com", hashed_password="x")
    db_session.add(user)
    await db_session.flush()
    project = Project(user_id=user.id, name="autosave", description="plain text")
    db_session.add(project)
    await db_session.flush()
    now = datetime.now(UTC)
    recent = Timeline(
        project_id=project.id,
        version_number=1,
        timeline_json={"clips": [1]},
        total_duration=1.0,
        status=TimelineStatus.DRAFT,
        created_at=now,
        updated_at=now,
    )
    stale = Timeline(
        project_id=project.id,
        version_number=1,
        timeline_json={"clips": [2]},
        total_duration=1.0,
        status=TimelineStatus.DRAFT,
        created_at=now - timedelta(days=2),
        updated_at=now - timedelta(days=2),
    )
    db_session.add_all([recent, stale])
    await db_session.commit()

    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    service = AutosaveService(interval_seconds=300)
    assert await service._run_autosave(factory) == 1  # only the recent one
    # Watermark advanced + dedupe: an immediate second pass saves nothing.
    assert await service._run_autosave(factory) == 0

    async with factory() as db:
        refreshed = await db.get(Project, project.id)
        plain, versions = unpack_project_versions(refreshed.description)
    assert plain == "plain text"
    assert len(versions) == 1
    assert versions[0]["timeline_id"] == str(recent.id)


# ------------------------------------------------------------ Leak ban -----

def test_no_exception_text_leaks_in_ai_director_or_templates():
    for rel in ("backend/app/api/ai_director.py", "backend/app/api/templates.py"):
        source = (REPO_ROOT / rel).read_text()
        assert not re.search(r"detail\s*=\s*str\(", source), rel
        assert not re.search(r"detail\s*=\s*f[\"'][^\"']*\{(str\(e\)|e|exc)\}", source), rel


# ---------------------------------------------------------------- Config ---

def _prod_settings(**overrides):
    from app.core.config import Settings

    kwargs = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "x" * 48,
        "DATABASE_URL": "postgresql+asyncpg://director:realpassword@db:5432/app",
        "DATABASE_URL_SYNC": "postgresql://director:realpassword@db:5432/app",
        "REDIS_URL": "redis://:realpassword@redis:6379/0",
        "BACKEND_CORS_ORIGINS": "https://app.example.com",
        "CELERY_ENABLED": True,
        "RENDER_SYNC_FALLBACK": False,
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def test_placeholder_secret_rejected_in_prod_even_when_long():
    with pytest.raises(ValueError, match="SECRET_KEY"):
        _prod_settings(SECRET_KEY="REPLACE_WITH_AT_LEAST_32_CHARS_RANDOM_SECRET")


def test_placeholder_db_and_redis_passwords_rejected_in_prod():
    with pytest.raises(ValueError, match="DATABASE_URL"):
        _prod_settings(
            DATABASE_URL=(
                "postgresql+asyncpg://director:REPLACE_WITH_STRONG_DB_PASSWORD@db:5432/app"
            )
        )
    with pytest.raises(ValueError, match="REDIS_URL"):
        _prod_settings(REDIS_URL="redis://:REPLACE_WITH_STRONG_REDIS_PASSWORD@redis:6379/0")


def test_valid_prod_settings_and_version_unified():
    from app.core.config import APP_VERSION

    settings = _prod_settings()
    assert APP_VERSION == "1.0.0"
    assert settings.APP_VERSION == "1.0.0"
    assert settings.TRANSCRIPTION_ENABLED is False
    checks = settings.validate_production_config()["checks"]
    assert checks["secret_key_strong"] is True
    assert checks["redis_authenticated"] is True


def test_invalid_environment_and_enum_values_rejected():
    from app.core.config import Settings

    with pytest.raises(ValueError, match="ENVIRONMENT"):
        Settings(ENVIRONMENT="prodution", SECRET_KEY="x" * 48)
    with pytest.raises(ValueError):
        Settings(ENVIRONMENT="test", SECRET_KEY="x" * 48, STORAGE_PROVIDER="gcs")
    with pytest.raises(ValueError):
        Settings(ENVIRONMENT="test", SECRET_KEY="x" * 48, PERCEPTION_OCR_ENGINE="magic")
    # S3 fails fast at config time (honest, not per-request 500s):
    # media streaming/render/backup require local paths.
    with pytest.raises(ValueError, match="STORAGE_PROVIDER=s3 is not supported"):
        Settings(ENVIRONMENT="test", SECRET_KEY="x" * 48, STORAGE_PROVIDER="S3")


# --------------------------------------------------------- Env / compose ---

def test_env_example_covers_every_settings_field():
    from app.core.config import Settings

    text = (REPO_ROOT / ".env.example").read_text()
    mentioned = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", text, flags=re.MULTILINE))
    missing = set(Settings.model_fields) - mentioned
    assert not missing, f".env.example missing Settings fields: {sorted(missing)}"
    for prefix in ("PERCEPTION_", "LLM_", "S3_"):
        assert any(k.startswith(prefix) for k in mentioned), prefix


def test_prod_compose_forwards_config_and_transcription_defaults_false():
    services = _compose()["services"]
    required_prefixes = ("PERCEPTION_", "LLM_", "S3_")
    for name in BACKEND_SERVICES:
        env = _env_keys(services[name])
        for prefix in required_prefixes:
            assert any(k.startswith(prefix) for k in env), f"{name} missing {prefix}*"
        assert env["TRANSCRIPTION_ENABLED"] == "${TRANSCRIPTION_ENABLED:-false}", name
        assert env["APP_VERSION"] == "${APP_VERSION:-1.0.0}", name


def test_prod_compose_redis_auth_persistence_and_beat():
    compose = _compose()
    redis = compose["services"]["redis"]
    command = str(redis["command"])
    assert "--appendonly yes" in command
    assert "--requirepass" in command and "REDIS_PASSWORD" in command
    assert "--maxmemory-policy noeviction" in command
    assert any(str(v).startswith("redis_data:") for v in redis["volumes"])
    assert "redis_data" in compose["volumes"]

    maintenance = compose["services"]["worker-maintenance"]["command"]
    assert "--beat" in maintenance  # periodic tasks actually get scheduled
    assert "dead_letter" in maintenance  # dead-letter records are consumed
