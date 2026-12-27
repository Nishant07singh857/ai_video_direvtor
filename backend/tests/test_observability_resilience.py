"""Observability + resilience: JSON logging, /metrics, deep health, degradation.

Failure modes are mocked at the probe/session boundary: DB down, Redis absent,
FFmpeg missing, disk unreadable, Celery enabled with no workers, and an
unhandled exception in a handler.  Every path must return a clean, honest
error (503/500 JSON, no stack trace, no leaked internals) and emit an
alert-ready log signal.
"""

from __future__ import annotations

import json
import logging
import uuid

import pytest
from sqlalchemy.exc import OperationalError

from app.core import observability
from app.core.config import settings
from app.core.database import get_db
from app.core.logger import JsonFormatter, StructuredLogger, request_id_var, sanitize_request_id
from app.core.monitoring import MetricsCollector, metrics, normalize_route
from app.main import app


# --------------------------------------------------------------------------- #
# Structured JSON logging
# --------------------------------------------------------------------------- #
def test_sanitize_request_id():
    assert sanitize_request_id("abc-123_X.y") == "abc-123_X.y"
    for bad in (None, "", "a b", "x\ny", "a" * 65, '"; DROP'):
        minted = sanitize_request_id(bad)
        assert len(minted) == 32 and minted.isalnum()


def test_json_formatter_fields_and_request_id():
    token = request_id_var.set("req-42")
    try:
        record = logging.LogRecord("api.request", logging.INFO, __file__, 1,
                                   "GET /x", (), None)
        record.structured_fields = {"status_code": 200, "duration_ms": 1.5}
        payload = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert payload["level"] == "INFO" and payload["logger"] == "api.request"
    assert payload["request_id"] == "req-42" and payload["status_code"] == 200
    assert payload["timestamp"].endswith("Z")


def test_alert_log_signal(caplog):
    logger = StructuredLogger("test.alerts")
    with caplog.at_level(logging.ERROR):
        logger.alert("dependency_down", "redis probe failed", dependency="redis")
    record = caplog.records[-1]
    assert record.structured_fields["alert"] is True
    assert record.structured_fields["event"] == "dependency_down"


# --------------------------------------------------------------------------- #
# Metrics collector unit behaviour
# --------------------------------------------------------------------------- #
def test_normalize_route_collapses_ids():
    assert normalize_route(f"/api/v1/projects/{uuid.uuid4()}") == "/api/v1/projects/{id}"
    assert normalize_route("/api/v1/projects/123/media/9") == "/api/v1/projects/{id}/media/{id}"
    assert normalize_route("/health") == "/health"


def test_prometheus_histogram_errors_and_queue_unavailable():
    collector = MetricsCollector()
    collector.record_request("GET", "/api/v1/projects/abc", 200, 40.0,
                             route="/api/v1/projects/{project_id}")
    collector.record_request("POST", "/api/v1/rendering/jobs", 503, 900.0,
                             route="/api/v1/rendering/jobs")
    collector.record_rate_limited()
    collector.inc_in_flight()
    text = collector.prometheus_text()
    assert 'http_requests_total{method="GET",route="/api/v1/projects/{project_id}",status="200"} 1' in text
    assert 'http_errors_total{method="POST",route="/api/v1/rendering/jobs",status="503"} 1' in text
    assert 'http_request_duration_seconds_bucket{method="GET",route="/api/v1/projects/{project_id}",le="0.05"} 1' in text
    assert 'http_request_duration_seconds_count{method="POST",route="/api/v1/rendering/jobs"} 1' in text
    assert "http_rate_limited_total 1" in text
    assert "http_requests_in_flight 1" in text
    # Unknown queue depth is exported as unavailable, never as a fake zero.
    assert "job_queue_depth_available 0" in text
    assert "job_queue_depth{" not in text
    collector.set_queue_depth({"queued": 3, "running": 1})
    text = collector.prometheus_text()
    assert 'job_queue_depth{status="queued"} 3' in text
    assert "job_queue_depth_available 1" in text


# --------------------------------------------------------------------------- #
# Middleware: request-id, error shape, metrics recording
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_request_id_echoed_and_invalid_replaced(client):
    ok = await client.get("/", headers={"X-Request-ID": "trace-me-1"})
    assert ok.headers["x-request-id"] == "trace-me-1"
    bad = await client.get("/", headers={"X-Request-ID": "bad id\ninjected"})
    assert bad.headers["x-request-id"] != "bad id\ninjected"
    assert len(bad.headers["x-request-id"]) == 32


@pytest.mark.asyncio
async def test_404_error_shape_has_request_id(client):
    resp = await client.get("/api/v1/definitely-not-a-route",
                            headers={"X-Request-ID": "req-404"})
    assert resp.status_code == 404
    body = resp.json()
    assert body["request_id"] == "req-404" and "detail" in body


@pytest.mark.asyncio
async def test_metrics_endpoint_prometheus_and_route_template(client):
    metrics.reset()
    await client.get("/")
    await client.get(f"/api/v1/projects/{uuid.uuid4()}")  # 401, template label
    resp = await client.get("/metrics")
    assert resp.status_code == 200
    assert "text/plain" in resp.headers["content-type"]
    text = resp.text
    assert "# TYPE http_requests_total counter" in text
    assert "# TYPE http_request_duration_seconds histogram" in text
    assert 'route="/"' in text
    # Raw UUID must never appear as a label value (cardinality / leakage).
    assert str(uuid.UUID(int=0)) not in text
    assert "job_queue_depth_available 1" in text  # test DB readable
    assert 'job_queue_depth{status="queued"}' in text


# --------------------------------------------------------------------------- #
# Graceful degradation
# --------------------------------------------------------------------------- #
class _BrokenSession:
    async def execute(self, *_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("connection refused: secret-host"))

    async def rollback(self):
        raise RuntimeError("rollback also fails")

    async def close(self):
        pass


@pytest.fixture
def broken_db():
    async def override():
        yield _BrokenSession()

    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override
    yield
    app.dependency_overrides.clear()
    app.dependency_overrides.update(original)


@pytest.mark.asyncio
async def test_db_down_health_degraded_no_leak(client, broken_db):
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200  # informational report
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["ok"] is False
    assert "secret-host" not in resp.text and "Traceback" not in resp.text


@pytest.mark.asyncio
async def test_db_down_readiness_and_db_probe_503(client, broken_db):
    ready = await client.get("/api/v1/health/ready")
    assert ready.status_code == 503
    assert ready.json()["status"] == "not_ready"
    assert ready.json()["checks"]["database"] is False
    probe = await client.get("/api/v1/health/db")
    assert probe.status_code == 503
    assert probe.json()["error"] == "database unavailable"


@pytest.mark.asyncio
async def test_redis_absent_503_clean(client, monkeypatch):
    # Required Redis (Celery on) down = 503 unhealthy, clean body.
    async def fake_redis():
        return {"ok": False, "status": "unavailable", "required": True,
                "optional": False, "detail": "Celery on hai; Redis broker chahiye"}

    monkeypatch.setattr("app.api.health.check_redis", fake_redis)
    resp = await client.get("/api/v1/health/redis")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "unhealthy" and body["redis"] == "unavailable"
    assert body["required"] is True and body["optional"] is False


@pytest.mark.asyncio
async def test_redis_probe_unreachable_is_honest(monkeypatch):
    # Test env has Celery disabled: Redis is optional, so unreachable is
    # honestly not-ok but labelled optional (landing must not show red).
    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:63999/0")
    check = await observability.check_redis()
    assert check["ok"] is False
    assert check["status"] == "unavailable_optional"
    assert check["optional"] is True and check["required"] is False


@pytest.mark.asyncio
async def test_ffmpeg_missing_reported_not_fatal(client, monkeypatch):
    monkeypatch.setattr(settings, "FFMPEG_PATH", "/nonexistent/ffmpeg")
    assert observability.check_ffmpeg() == {"ok": False, "status": "missing"}
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json()["checks"]["ffmpeg"]["ok"] is False
    assert "/nonexistent" not in resp.text  # no absolute path leak


@pytest.mark.asyncio
async def test_disk_failure_degrades_gracefully(client, monkeypatch):
    def boom(_path):
        raise OSError("disk gone")

    monkeypatch.setattr("app.api.health.shutil.disk_usage", boom)
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    disk = resp.json()["checks"]["disk"]
    assert disk == {"free_gb": None, "total_gb": None, "ok": False}


@pytest.mark.asyncio
async def test_celery_disabled_is_healthy_by_design(client):
    resp = await client.get("/api/v1/health/celery")
    assert resp.status_code == 200
    assert resp.json()["celery"] == "disabled"  # sync fallback, not "connected"


@pytest.mark.asyncio
async def test_celery_enabled_no_workers_unhealthy(monkeypatch):
    monkeypatch.setattr(settings, "CELERY_ENABLED", True)
    monkeypatch.setattr(observability, "_celery_ping", lambda: False)
    check = await observability.check_celery()
    assert check == {"ok": False, "status": "no_workers"}


@pytest.mark.asyncio
async def test_queue_depth_none_when_db_down():
    assert await observability.job_queue_depth(_BrokenSession()) is None


# --------------------------------------------------------------------------- #
# Unhandled exceptions -> clean 500 / DB errors -> clean 503
# --------------------------------------------------------------------------- #
@pytest.fixture
def boom_routes():
    """Register throwaway failing routes, removing them afterwards so the
    route-count contract test is unaffected by test order."""
    _register_boom_routes()
    yield
    app.routes[:] = [r for r in app.routes
                     if getattr(r, "path", "") not in ("/__test_boom", "/__test_db_boom")]


def _register_boom_routes():
    if any(getattr(r, "path", "") == "/__test_boom" for r in app.routes):
        return

    @app.get("/__test_boom", include_in_schema=False)
    async def boom():
        raise RuntimeError("kaboom with internal detail")

    @app.get("/__test_db_boom", include_in_schema=False)
    async def db_boom():
        raise OperationalError("SELECT", {}, Exception("host=secret-db"))


@pytest.mark.asyncio
async def test_unhandled_exception_clean_500(client, caplog, boom_routes):
    metrics.reset()
    with caplog.at_level(logging.ERROR):
        resp = await client.get("/__test_boom", headers={"X-Request-ID": "req-boom"})
    assert resp.status_code == 500
    assert resp.json() == {"detail": "Internal server error.", "request_id": "req-boom"}
    assert "kaboom" not in resp.text and "Traceback" not in resp.text
    events = [r.structured_fields.get("event") for r in caplog.records
              if hasattr(r, "structured_fields")]
    assert "unhandled_exception" in events and "http_5xx" in events
    assert metrics.snapshot()["errors_5xx_total"] == 1


@pytest.mark.asyncio
async def test_db_exception_clean_503(client, boom_routes):
    resp = await client.get("/__test_db_boom")
    assert resp.status_code == 503
    assert resp.json()["detail"] == "Database unavailable. Retry shortly."
    assert "secret-db" not in resp.text


@pytest.mark.asyncio
async def test_deep_health_shape(client):
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    checks = resp.json()["checks"]
    for key in ("database", "disk", "ffmpeg", "redis", "celery", "job_queue"):
        assert key in checks
    assert checks["celery"]["status"] == "disabled"
    root = await client.get("/health")
    assert root.status_code == 200
    assert root.json()["status"] in ("healthy", "degraded")
    assert "job_queue" in root.json()["checks"]
