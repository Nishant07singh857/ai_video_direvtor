"""Security hardening: headers middleware, auth rate limit, CORS guard.

These tests build a minimal FastAPI app with only the owned middleware
(``app.core.security_headers``) so they prove the module's behaviour
independently of ``app.main`` wiring.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security_headers import (
    AuthRateLimitMiddleware,
    SecurityHeadersMiddleware,
    install_security,
    security_headers,
    validate_cors_origins,
)


async def _no_redis():
    raise ConnectionError('no redis in unit tests')


def _local_limiter(**kw) -> SlidingWindowRateLimiter:
    # Deterministic in-process fallback path; Redis path is covered by
    # tests/test_infra_security.py with a fake Redis.
    return SlidingWindowRateLimiter(redis_factory=_no_redis, **kw)


def _app(**install_kwargs) -> TestClient:
    install_kwargs.setdefault('limiter', _local_limiter())
    app = FastAPI()

    @app.get("/api/v1/projects")
    def projects():
        return {"ok": True}

    @app.post("/api/v1/auth/login")
    def login():
        return {"access_token": "x", "token_type": "bearer"}

    @app.post("/api/v1/auth/register")
    def register():
        return {"ok": True}

    @app.get("/docs-probe")
    def docs_probe():
        return {"ok": True}

    install_security(app, **install_kwargs)
    return TestClient(app, raise_server_exceptions=False)


# --- headers -------------------------------------------------------------

def test_security_headers_present_on_api_response():
    resp = _app(environment="development").get("/api/v1/projects")
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]
    assert "camera=()" in resp.headers["permissions-policy"]
    assert resp.headers["cross-origin-opener-policy"] == "same-origin"
    assert resp.headers["cross-origin-resource-policy"] == "same-site"
    assert "server" not in resp.headers


def test_hsts_only_on_https_or_forced_production():
    dev = _app(environment="development").get("/api/v1/projects")
    assert "strict-transport-security" not in dev.headers
    prod = _app(environment="production").get("/api/v1/projects")
    assert "max-age=63072000" in prod.headers["strict-transport-security"]
    https = security_headers(path="/api/v1/projects", scheme="https")
    assert "includeSubDomains" in https["Strict-Transport-Security"]


def test_auth_responses_are_no_store_and_docs_exempt_from_csp():
    client = _app(environment="development")
    assert client.post("/api/v1/auth/login").headers["cache-control"] == "no-store"
    assert "Content-Security-Policy" not in security_headers(
        path="/docs", scheme="http"
    )
    assert "Content-Security-Policy" in security_headers(
        path="/api/v1/projects", scheme="http"
    )


def test_existing_headers_are_not_overwritten():
    app = FastAPI()

    @app.get("/x")
    def x():
        from fastapi.responses import JSONResponse

        return JSONResponse({}, headers={"X-Frame-Options": "SAMEORIGIN"})

    app.add_middleware(SecurityHeadersMiddleware)
    resp = TestClient(app).get("/x")
    assert resp.headers["x-frame-options"] == "SAMEORIGIN"


# --- auth rate limiting ----------------------------------------------------

def test_login_rate_limited_after_10_per_minute():
    client = _app(environment="development")
    for _ in range(10):
        assert client.post("/api/v1/auth/login").status_code == 200
    blocked = client.post("/api/v1/auth/login")
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    # Other routes are unaffected by the auth bucket.
    assert client.get("/api/v1/projects").status_code == 200


def test_register_limit_is_stricter_than_login():
    client = _app(environment="development")
    for _ in range(5):
        assert client.post("/api/v1/auth/register").status_code == 200
    assert client.post("/api/v1/auth/register").status_code == 429


def test_rate_limit_disabled_in_test_environment():
    client = _app(environment="test")
    for _ in range(15):
        assert client.post("/api/v1/auth/login").status_code == 200


def test_rate_limit_window_expires_and_buckets_are_per_ip():
    now = [1000.0]
    app = FastAPI()

    @app.post("/api/v1/auth/login")
    def login():
        return {"ok": True}

    app.add_middleware(AuthRateLimitMiddleware, limiter=_local_limiter(clock=lambda: now[0], monotonic=lambda: now[0]))
    client = TestClient(app)
    for _ in range(10):
        assert client.post("/api/v1/auth/login").status_code == 200
    assert client.post("/api/v1/auth/login").status_code == 429
    now[0] += 61.0  # window slides past the first hits
    assert client.post("/api/v1/auth/login").status_code == 200


def test_forwarded_for_ignored_unless_trust_proxy():
    app = FastAPI()

    @app.post("/api/v1/auth/login")
    def login():
        return {"ok": True}

    app.add_middleware(AuthRateLimitMiddleware, limiter=_local_limiter())  # trust_proxy=False default
    client = TestClient(app)
    for i in range(10):
        resp = client.post(
            "/api/v1/auth/login", headers={"X-Forwarded-For": f"10.0.0.{i}"}
        )
        assert resp.status_code == 200
    # Spoofed rotating XFF must not mint fresh buckets.
    resp = client.post(
        "/api/v1/auth/login", headers={"X-Forwarded-For": "10.9.9.9"}
    )
    assert resp.status_code == 429


# --- CORS guard --------------------------------------------------------------

def test_cors_wildcard_rejected_with_credentials():
    with pytest.raises(ValueError):
        validate_cors_origins(["*"], environment="development")
    assert validate_cors_origins(
        ["*"], environment="development", allow_credentials=False
    ) == ["*"]


def test_cors_plain_http_rejected_in_production_only():
    with pytest.raises(ValueError):
        validate_cors_origins(["http://evil.example.com"], environment="production")
    assert validate_cors_origins(
        ["http://localhost:3000"], environment="production"
    ) == ["http://localhost:3000"]
    assert validate_cors_origins(
        ["https://app.example.com"], environment="production"
    ) == ["https://app.example.com"]
