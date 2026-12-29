"""Gap 3 proof tests: CI tests the production path.

EXPECTED_ROUTE_COUNT is the documented constant CI asserts against
(.github/workflows/ci.yml backend-sqlite job).  Counted recursively via
``count_routes`` (all leaf Starlette routes incl. docs/openapi/websocket):
FastAPI >=0.16x keeps included routers nested as ``_IncludedRouter``
entries in ``app.routes`` instead of flattening them, so plain
``len(app.routes)`` undercounts.  Update it deliberately, in the same PR,
when routes are added/removed.
NOTE for coordinator: other teams adding/removing routes in this wave must
adjust this number at merge time.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# 325 on main 2ace765; +1 batch-export jobs (infra), +8 upload-resume
# (5 chunked-upload, 2 processing-status, 1 retry-processing),
# +1 perception status (perception), +1 integrations status
# (docs-external) = 336. count_routes is recursive (leaf routes).
EXPECTED_ROUTE_COUNT = 343  # 337 +2 frontend (utility download, review video stream) +4 backend (change-password, password-reset x2, delete account)


def count_routes(routes) -> int:
    """Leaf-route count, descending into nested included routers."""
    total = 0
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            total += count_routes(included.routes)
        else:
            total += 1
    return total


def test_route_count_matches_documented_constant():
    from app.main import app

    actual = count_routes(app.routes)
    assert actual == EXPECTED_ROUTE_COUNT, (
        f"routes={actual} expected={EXPECTED_ROUTE_COUNT}; "
        "if intentional update EXPECTED_ROUTE_COUNT in this file"
    )


def test_ci_has_postgres_redis_docker_and_real_gates():
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "pgvector/pgvector:pg16" in ci
    assert "redis:7-alpine" in ci
    assert "services:" in ci
    assert "alembic upgrade head" in ci
    assert "alembic check" in ci
    assert "docker build -f docker/Dockerfile.backend" in ci
    assert "docker build -f docker/Dockerfile.frontend" in ci
    assert "docker compose -f docker-compose.prod.yml config" in ci
    assert "EXPECTED_ROUTE_COUNT" in ci
    assert "|| true" not in ci  # mypy gate must not be a silent no-op
    assert 'pip install "mypy==1.10.0" "ruff==0.4.4"' in ci
    assert "ruff check" in ci
    assert "npm run lint" in ci
    assert "--cov-fail-under=" in ci


def test_requirements_and_pyproject_do_not_drift():
    req = [
        line.strip()
        for line in (ROOT / "backend/requirements.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    pyproject = (ROOT / "backend/pyproject.toml").read_text()
    for dep in req:
        assert f'"{dep}"' in pyproject, f"{dep} missing/drifted in pyproject.toml"
    # dev-only pins live in pyproject dev extras + CI, not prod requirements
    assert '"mypy==1.10.0"' in pyproject
    assert '"ruff==0.4.4"' in pyproject
    assert not any(d.startswith("mypy") or d.startswith("ruff") for d in req)


def test_health_disk_does_not_gate_overall_status():
    src = (ROOT / "backend/app/api/health.py").read_text()
    assert 'disk_usage(settings.MEDIA_STORAGE_ROOT)' in src
    assert 'disk_usage(".")' not in src
    assert 'overall = "healthy" if db_ok else "degraded"' in src
