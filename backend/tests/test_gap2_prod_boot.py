"""Gap 2 proof tests: prod first-boot failures.

Each test fails on d472315 (plain postgres image, missing frontend/public,
whole-DB per-project backup, credentials in pg_dump argv) and passes after.
Static file checks are used where Docker/Postgres are unavailable locally;
CI (backend-postgres + docker jobs) is the live proof.
"""
import json
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_pgvector_image_in_both_compose_files():
    for rel in ("docker-compose.prod.yml", "docker/docker-compose.yml"):
        text = (ROOT / rel).read_text()
        assert "pgvector/pgvector:pg16" in text, rel
        assert "postgres:16-alpine" not in text, rel


def test_extension_migration_runs_before_vector_column():
    versions = ROOT / "backend/alembic/versions"
    ext = (versions / "e1a2b3c4d5f6_create_pgvector_extension.py").read_text()
    assert "CREATE EXTENSION IF NOT EXISTS vector" in ext
    assert 'bind.dialect.name == "postgresql"' in ext  # SQLite-guarded
    c1f2 = (versions / "c1f2e3a4b5d6_sync_video_shots_columns.py").read_text()
    assert 'down_revision: Union[str, None] = "e1a2b3c4d5f6"' in c1f2


def test_frontend_public_assets_exist_and_dockerfile_hardened():
    assert (ROOT / "frontend/public/favicon.svg").is_file()
    assert (ROOT / "frontend/public/robots.txt").is_file()
    df = (ROOT / "docker/Dockerfile.frontend").read_text()
    assert "npm ci || npm install" not in df
    assert "node:20-alpine" in df  # aligned with CI setup-node 20
    assert "USER node" in df
    assert "HEALTHCHECK" in df


def test_backend_dockerfile_has_postgresql_client_16():
    df = (ROOT / "docker/Dockerfile.backend").read_text()
    assert "postgresql-client-16" in df


def test_backup_source_has_no_credentials_in_argv_and_no_whole_db_zip():
    src = (ROOT / "backend/app/core/backup.py").read_text()
    assert "PGPASSWORD" in src
    # pg_dump argv must not embed the connection URL (which contains password)
    assert '"--no-owner", "--no-privileges", sync_url' not in src
    assert "project_scoped_dump.json" in src
    assert "dump_scope" in src


@pytest.mark.asyncio
async def test_scoped_backup_restore_roundtrip_restores_related_rows(
    db_session, test_user, test_project, tmp_path, monkeypatch
):
    """Backup -> delete project (cascade) -> restore brings back project,
    media row+bytes, timeline AND a related analysis/effects row that the
    old manifest-only restore lost; another project's rows are NOT in zip."""
    import uuid

    from sqlalchemy import delete, select

    from app.core.backup import DatabaseBackupManager
    from app.models.media import MediaAsset, MediaStatus, MediaType
    from app.models.phase4 import Timeline, TimelineStatus
    from app.models.project import Project
    from app.services import storage as storage_mod

    monkeypatch.setattr(
        storage_mod, "_local_storage",
        storage_mod.LocalStorageService(str(tmp_path / "media")),
    )
    storage = storage_mod.get_storage_service()

    other = Project(id=uuid.uuid4(), name="OtherUserProject", user_id=test_user.id)
    db_session.add(other)
    asset = MediaAsset(
        id=uuid.uuid4(), project_id=test_project.id,
        original_filename="clip.mp4", storage_key="media/clip.mp4",
        mime_type="video/mp4", checksum="x", media_type=MediaType.VIDEO,
        status=MediaStatus.READY, duration=1.0, file_size=4,
    )
    db_session.add(asset)
    tl = Timeline(
        id=uuid.uuid4(), project_id=test_project.id,
        timeline_json={"tracks": [], "total_duration": 0},
        total_duration=0.0, version_number=1, status=TimelineStatus.DRAFT,
    )
    db_session.add(tl)
    await db_session.flush()

    # Related row the old restore lost: an analysis job for the media asset.
    from app.models.analysis import AnalysisJob, AnalysisStatus, AnalysisType

    job = AnalysisJob(
        id=uuid.uuid4(), media_asset_id=asset.id,
        analysis_type=AnalysisType.SHOT_DETECTION, status=AnalysisStatus.COMPLETED,
    )
    db_session.add(job)
    await db_session.commit()

    import io
    storage.save("media/clip.mp4", io.BytesIO(b"DATA"))

    mgr = DatabaseBackupManager(backup_dir=str(tmp_path / "backups"))
    # backup_dir property also checks BACKUPS_ROOT vs MEDIA root via settings;
    # explicit dir outside media root is fine.
    result = await mgr.backup_project(db_session, test_project)
    assert result["dump_scope"] == "project"
    assert "path" not in result
    with zipfile.ZipFile(tmp_path / "backups" / result["filename"]) as zf:
        names = zf.namelist()
        assert "project_scoped_dump.json" in names
        assert "sqlite_dump.sql" not in names and "pg_dump.sql" not in names
        dump = json.loads(zf.read("project_scoped_dump.json"))
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["dump_scope"] == "project"
    dumped_project_ids = {r["id"] for r in dump["tables"].get("projects", [])}
    assert dumped_project_ids == {str(test_project.id)}  # no whole-DB leak
    assert str(other.id) not in json.dumps(dump)
    assert dump["tables"].get("analysis_jobs"), "related rows must be scoped in"

    # Delete project + related rows + media bytes, then restore.
    await db_session.execute(delete(AnalysisJob).where(AnalysisJob.id == job.id))
    await db_session.execute(delete(Timeline).where(Timeline.id == tl.id))
    await db_session.execute(delete(MediaAsset).where(MediaAsset.id == asset.id))
    await db_session.execute(delete(Project).where(Project.id == test_project.id))
    await db_session.commit()
    Path(storage.get_path("media/clip.mp4")).unlink()

    restored = await mgr.restore_full_project(
        db_session, test_user.id, result["filename"]
    )
    assert restored["dump_applied"] is True
    assert restored["media_assets_restored"] == 1
    assert restored["timelines_restored"] == 1
    assert restored["scoped_rows_restored"] >= 1

    proj = (await db_session.execute(
        select(Project).where(Project.id == test_project.id))).scalar_one_or_none()
    assert proj is not None
    job_back = (await db_session.execute(
        select(AnalysisJob).where(AnalysisJob.id == job.id))).scalar_one_or_none()
    assert job_back is not None, "analysis row lost on restore (old bug)"
    assert Path(storage.get_path("media/clip.mp4")).read_bytes() == b"DATA"
