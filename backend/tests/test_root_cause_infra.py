"""Root-cause infra slice locks (audit-infra.md 2026-12-29).

Exact env parity (Settings == .env.example == prod compose anchor),
staging guards, numeric bounds, dead config/deps/files, .dockerignore,
compose operational shape, and doc counts. Static/config only -- no
live Docker/Postgres needed.
"""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
BACKEND_SERVICES = ("api", "worker-render", "worker-ai",
                    "worker-maintenance", "migrate")


def _compose():
    return yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text())


def _env_dict(service):
    env = {}
    for item in service.get("environment") or []:
        key, _, value = str(item).partition("=")
        env[key] = value
    return env


def _prod_kwargs(**overrides):
    kwargs = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "x" * 48,
        "DATABASE_URL": "postgresql+asyncpg://director:realpw@db:5432/app",
        "DATABASE_URL_SYNC": "postgresql://director:realpw@db:5432/app",
        "REDIS_URL": "redis://:realpassword@redis:6379/0",
        "BACKEND_CORS_ORIGINS": "https://app.example.com",
        "CELERY_ENABLED": True,
        "RENDER_SYNC_FALLBACK": False,
    }
    kwargs.update(overrides)
    return kwargs


def test_env_parity_exact_settings_example_compose():
    from app.core.config import Settings

    fields = set(Settings.model_fields)
    example = set(re.findall(
        r"^#?\s*([A-Z][A-Z0-9_]+)=",
        (ROOT / ".env.example").read_text(), flags=re.MULTILINE))
    # .env.example also documents compose-only vars.
    compose_only = {"POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB",
                    "REDIS_PASSWORD", "NEXT_PUBLIC_API_URL"}
    assert fields <= example, f".env.example missing {sorted(fields - example)}"
    assert example - fields - compose_only == set(), (
        f".env.example documents non-Settings vars: "
        f"{sorted(example - fields - compose_only)}")
    services = _compose()["services"]
    for name in BACKEND_SERVICES:
        keys = set(_env_dict(services[name])) - {"HF_HOME"}
        assert keys == fields, (
            f"{name} env drift: missing={sorted(fields - keys)} "
            f"extra={sorted(keys - fields)}")


def test_compose_defaults_match_code_and_localhost_binds():
    from app.core.config import Settings

    services = _compose()["services"]
    env = _env_dict(services["api"])
    assert env["PERCEPTION_OCR_ENGINE"].endswith(":-tesseract}")
    assert Settings.model_fields["PERCEPTION_OCR_ENGINE"].default == "tesseract"
    assert env["PERCEPTION_MAX_FRAMES"].endswith(":-900}")
    assert Settings.model_fields["PERCEPTION_MAX_FRAMES"].default == 900
    assert services["api"]["ports"] == ["127.0.0.1:8000:8000"]
    assert services["frontend"]["ports"] == ["127.0.0.1:3000:3000"]
    # Migrations run once; api/workers wait for them.
    assert services["migrate"]["command"] == "alembic upgrade head"
    assert "alembic" not in services["api"]["command"]
    for name in BACKEND_SERVICES[0:4]:
        dep = services[name]["depends_on"]["migrate"]
        assert dep["condition"] == "service_completed_successfully", name
    assert "version" not in _compose()


def test_dockerignore_excludes_secrets_and_caches():
    text = (ROOT / ".dockerignore").read_text()
    for needle in (".env", "node_modules", ".next", "__pycache__",
                   "backend/media", "*.db", ".git"):
        assert needle in text, needle
    assert "!**/.env.example" in text


def test_dead_config_fields_removed():
    from app.core.config import Settings

    for dead in ("PUBLIC_API_URL", "ALLOW_MOCK_AI", "CELERY_TASK_ALWAYS_EAGER"):
        assert dead not in Settings.model_fields, dead


def test_staging_gets_production_guards():
    from app.core.config import Settings

    base = _prod_kwargs(ENVIRONMENT="staging")
    assert Settings(**base).ENVIRONMENT == "staging"
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(**{**base, "SECRET_KEY": "REPLACE_WITH_A_LONG_PLACEHOLDER_SECRET"})
    with pytest.raises(ValueError, match="DEBUG"):
        Settings(**{**base, "DEBUG": True})
    with pytest.raises(ValueError, match="CORS"):
        Settings(**{**base, "BACKEND_CORS_ORIGINS": "*"})
    with pytest.raises(ValueError, match="SQLite"):
        Settings(**{**base,
                    "DATABASE_URL": "sqlite+aiosqlite:///./x.db",
                    "DATABASE_URL_SYNC": "sqlite:///./x.db"})
    with pytest.raises(ValueError, match="S3_BUCKET"):
        Settings(**{**base, "STORAGE_PROVIDER": "s3"})
    with pytest.raises(ValueError, match="CELERY_ENABLED"):
        Settings(**{**base, "CELERY_ENABLED": False,
                    "RENDER_SYNC_FALLBACK": True})
    with pytest.raises(ValueError, match="API_V1_PREFIX"):
        Settings(**{**base, "API_V1_PREFIX": "/api/v2"})


def test_numeric_bounds():
    from app.core.config import Settings

    ok = dict(ENVIRONMENT="test", SECRET_KEY="x" * 48)
    for field, bad in [
        ("ACCESS_TOKEN_EXPIRE_MINUTES", 0),
        ("MAX_UPLOAD_SIZE", 0),
        ("LLM_TIMEOUT_SECONDS", -1),
        ("TRANSCRIPTION_TIMEOUT_SECONDS", 0),
        ("PERCEPTION_SAMPLE_INTERVAL_SECONDS", 0),
        ("PERCEPTION_CONFIDENCE_THRESHOLD", 1.5),
        ("PERCEPTION_MAX_FRAMES", 0),
        ("MEDIA_PROXY_CONCURRENCY", 10_000),
    ]:
        with pytest.raises(ValueError):
            Settings(**ok, **{field: bad})


def test_dead_deps_and_files_gone():
    req = (ROOT / "backend/requirements.txt").read_text()
    for dead in ("google-api-python-client", "google-auth-httplib2",
                 "google-auth-oauthlib", "structlog", "python-dotenv",
                 "pytest"):
        assert not any(
            line.startswith(dead) for line in req.splitlines()), dead
    dev = (ROOT / "backend/requirements-dev.txt").read_text()
    assert "pytest" in dev and "-r requirements.txt" in dev
    for dead_file in ("backend/app/services/collaboration_service.py",
                      "backend/app/services/safety.py",
                      "backend/app/services/video_engine_wrapper.py"):
        assert not (ROOT / dead_file).exists(), dead_file
    assert (ROOT / "backend/README.md").exists()
    assert (ROOT / "video_engine/README.md").exists()


def test_doc_counts_match_code():
    readme = (ROOT / "README.md").read_text()
    assert "51 API modules; 343 routes" in readme
    assert "59 SQLAlchemy ORM tables" in readme
    assert "17 explicit-DDL" in readme
    assert "cp backend/.env.example backend/.env" in readme
    api = (ROOT / "docs/API.md").read_text()
    assert "200" in api and "102 categories" in api
    arch = (ROOT / "docs/ARCHITECTURE.md").read_text()
    assert "59 SQLAlchemy tables" in arch and "17 explicit-DDL" in arch
    assert "graphify-out" not in (ROOT / "CLAUDE.md").read_text().split("NO graphify")[0]
