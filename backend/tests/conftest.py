import os
import secrets
import tempfile
from pathlib import Path

# Set safe process-local configuration BEFORE importing application modules.
# Neither service singletons nor background jobs may connect to a user's DB.
_preferred_temp = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "Temp" / "opencode"
_test_storage = tempfile.TemporaryDirectory(
    prefix="director-pytest-", dir=_preferred_temp if _preferred_temp.is_dir() else None,
)
_test_backups = tempfile.TemporaryDirectory(
    prefix="director-backups-", dir=_preferred_temp if _preferred_temp.is_dir() else None,
)
os.environ.update({
    "ENVIRONMENT": "test", "DEBUG": "false", "SECRET_KEY": secrets.token_urlsafe(48),
    "DATABASE_URL": "sqlite+aiosqlite:///:memory:", "DATABASE_URL_SYNC": "sqlite:///:memory:",
    "MEDIA_STORAGE_ROOT": _test_storage.name, "BACKUPS_ROOT": _test_backups.name, "STORAGE_PROVIDER": "local",
    "CELERY_ENABLED": "false", "RENDER_SYNC_FALLBACK": "true",
    "LLM_ENABLED": "false", "ALLOW_MOCK_AI": "false", "TRANSCRIPTION_ENABLED": "false",
})

import pytest
import asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models import User

from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles

@compiles(JSONB, 'sqlite')
def compile_jsonb_sqlite(type_, compiler, **kw):
    return 'JSON'

@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"

@pytest.fixture(scope="function")
async def test_engine(tmp_path, monkeypatch):
    from sqlalchemy import event
    from app.core import database
    from app.services import storage

    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.sqlite').as_posix()}", echo=False)
    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
    
    # Patch the global engine and async_session_maker so services use the test db
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "async_session_maker", sessionmaker(engine, class_=AsyncSession, expire_on_commit=False))
    monkeypatch.setattr(storage, "_local_storage", storage.LocalStorageService(str(tmp_path / "media")))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session(test_engine):
    async_session = sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        yield session

@pytest.fixture
async def client(test_engine):
    from app.core import database
    async def override_get_db():
        async with database.async_session_maker() as session:
            yield session

    original_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)

@pytest.fixture
async def test_user(db_session):
    from app.core.security import get_password_hash
    user = User(
        email="test@example.com",
        hashed_password=get_password_hash("testpassword"),
        full_name="Test User",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user

@pytest.fixture
async def auth_headers(client, test_user):
    response = await client.post(
        f"{settings.API_V1_PREFIX}/auth/login",
        data={"username": test_user.email, "password": "testpassword"},
    )
    token = response.json()["access_token"]
    # Keep the shared client unauthenticated unless headers or cookie login are explicitly used.
    client.cookies.clear()
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def test_project(db_session, test_user):
    from app.models.project import Project
    import uuid
    project = Project(
        id=uuid.uuid4(),
        name="Test Project",
        user_id=test_user.id,
    )
    db_session.add(project)
    await db_session.commit()
    await db_session.refresh(project)
    return project


@pytest.fixture
async def test_media(db_session, test_project):
    from app.models.media import MediaAsset, MediaStatus, MediaType
    import uuid
    asset = MediaAsset(
        id=uuid.uuid4(),
        project_id=test_project.id,
        original_filename="test_video.mp4",
        storage_key="media/test_video.mp4",
        mime_type="video/mp4",
        checksum="abc123checksum",
        media_type=MediaType.VIDEO,
        status=MediaStatus.READY,
        duration=30.0,
        file_size=1024 * 1024,
    )
    db_session.add(asset)
    await db_session.commit()
    await db_session.refresh(asset)
    return asset


@pytest.fixture
async def test_timeline(db_session, test_project):
    from app.models.phase4 import Timeline
    import uuid
    tl = Timeline(
        id=uuid.uuid4(),
        project_id=test_project.id,
        timeline_json={"tracks": [], "total_duration": 0},
        total_duration=0.0,
        version_number=1,
    )
    db_session.add(tl)
    await db_session.commit()
    await db_session.refresh(tl)
    return tl


def pytest_sessionfinish(session, exitstatus):
    """Dispose the global engine so pooled aiosqlite threads cannot keep
    the test process alive after the summary (outbox/dispatch paths use
    database.async_session_maker directly, outside the per-test engine
    fixture)."""
    from app.core import database

    try:
        asyncio.run(database.engine.dispose())
    except Exception:
        pass
