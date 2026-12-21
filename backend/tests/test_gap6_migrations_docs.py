"""Gap 6 proof tests: Alembic drift + frozen migrations + honest docs."""
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "backend/alembic/versions"


def test_render_jobs_duration_float_migration_exists():
    text = (VERSIONS / "d3f4a5b6c7e8_render_jobs_duration_float.py").read_text()
    assert 'down_revision: Union[str, None] = "c1f2e3a4b5d6"' in text
    assert "sa.Float()" in text and "sa.Integer()" in text
    model = (ROOT / "backend/app/models/rendering.py").read_text()
    assert "duration: Mapped[Optional[float]] = mapped_column(Float" in model


def test_frozen_migrations_have_no_live_metadata_ddl():
    for name in (
        "9d5f4f5c3a21_add_remaining_editor_tables.py",
        "b4c8e91a2d3f_add_org_acl_and_error_events.py",
    ):
        text = (VERSIONS / name).read_text()
        assert "Base.metadata.sorted_tables" not in text, name
        assert "from app.core.database import Base" not in text, name
        assert "import app.models" not in text, name
        assert "op.create_table(" in text, name


def test_docs_have_no_broken_windows_links_or_false_claims():
    for rel in ("README.md", "PROGRESS.md", "FIX_REPORT.md"):
        text = (ROOT / rel).read_text()
        assert "file:///" not in text, rel
    fix = (ROOT / "FIX_REPORT.md").read_text()
    assert "8/8" not in fix
    assert "0 drift" not in fix and "0 drifted" not in fix
    # Route count is stated WITH its counting method (verified 2026-12-16
    # integration: 315 total routes = 314 HTTP + 1 websocket, len(app.routes)).
    assert "314 HTTP routes" in fix and "315" in fix
    readme = (ROOT / "README.md").read_text()
    # faster-whisper==1.2.1 IS a dependency now (Gap 7); README claim must
    # state the opt-in/model-download terms, never unconditional transcription.
    assert "faster-whisper==1.2.1" in readme
    assert "TRANSCRIPTION_ENABLED" in (ROOT / ".env.example").read_text()


def test_stale_docs_marked_and_tb_status_real():
    for rel in (
        "testing_report.md",
        "docs/PROJECT_SPEC.md",
        "docs/deep_inspection/backend_dead_code.md",
    ):
        assert "STALE / HISTORICAL" in (ROOT / rel).read_text(errors="replace"), rel
    status = (ROOT / "teams/tb/STATUS.md").read_text().strip()
    assert status != "DONE"
    assert "Gap" in status


@pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL_SYNC"),
    reason="Postgres gate: set TEST_DATABASE_URL_SYNC (CI backend-postgres job)",
)
def test_postgres_extension_and_duration_type():
    """Live Postgres proof (CI): vector extension + duration double precision."""
    from sqlalchemy import create_engine, text

    engine = create_engine(os.environ["TEST_DATABASE_URL_SYNC"])
    with engine.connect() as conn:
        ext = conn.execute(
            text("SELECT extname FROM pg_extension WHERE extname='vector'")
        ).scalar()
        assert ext == "vector"
        dtype = conn.execute(
            text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_name='render_jobs' AND column_name='duration'"
            )
        ).scalar()
        assert dtype == "double precision"
        emb = conn.execute(
            text(
                "SELECT udt_name FROM information_schema.columns "
                "WHERE table_name='video_shots' AND column_name='embedding'"
            )
        ).scalar()
        assert emb == "vector"
