"""Security response headers + strict auth-endpoint rate limiting.

Wiring (the ONLY change needed in ``app/main.py``, right after the
``CORSMiddleware`` block so these wrap every route)::

    from app.core.security_headers import install_security
    install_security(app, environment=settings.ENVIRONMENT)

Why this module exists
----------------------
``app/main.py``'s observability middleware already sets
``X-Content-Type-Options``, ``X-Frame-Options: SAMEORIGIN`` and
``Referrer-Policy``, and applies a *global* 240 req/min/IP limit.  That
leaves two gaps this module closes without touching ``main.py``:

1. No CSP / HSTS / Permissions-Policy / cross-origin isolation headers.
2. Credential endpoints inherit the global 240/min budget, i.e. an
   attacker gets ~240 password guesses per minute per IP against
   ``POST /api/v1/auth/login`` (and the public review-link password).
   Here login/register/review get a much stricter per-IP budget.

Both middlewares are pure ASGI (not ``BaseHTTPMiddleware``) so streaming
``FileResponse`` media downloads are not buffered or broken.

Honest limits: the rate limiter is process-local (like the existing one
in ``main.py``).  With N uvicorn workers the effective limit is N x the
configured value; a shared Redis-backed limiter is the production-grade
follow-up.  ``X-Forwarded-For`` is NOT trusted by default (it is
spoofable when the app is directly exposed); pass ``trust_proxy=True``
only behind a proxy that strips/overwrites that header.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from typing import Any, Awaitable, Callable, MutableMapping, Optional

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# Strict CSP for a JSON/media API: nothing may load or be framed.
# Swagger UI / ReDoc need inline scripts+styles, so the docs paths are
# exempt (disable docs entirely in production via FastAPI(docs_url=None)
# in main.py for the strictest posture).
API_CSP = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'; sandbox"
)
DOCS_PATH_PREFIXES = ("/docs", "/redoc", "/openapi.json")
AUTH_PATH_PREFIX = "/api/v1/auth/"

_PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
    "interest-cohort=()"
)


def security_headers(
    *, path: str, scheme: str, force_hsts: bool = False
) -> dict[str, str]:
    """Return the header set for one response (pure, unit-testable)."""
    headers = {
        "X-Content-Type-Options": "nosniff",
        # DENY (stricter than main.py's SAMEORIGIN): an API response
        # should never be framed, even by itself.
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": _PERMISSIONS_POLICY,
        "Cross-Origin-Opener-Policy": "same-origin",
        # same-site (not same-origin) so the first-party frontend on a
        # sibling origin/subdomain can still embed signed media.
        "Cross-Origin-Resource-Policy": "same-site",
        "X-Permitted-Cross-Domain-Policies": "none",
    }
    if not path.startswith(DOCS_PATH_PREFIXES):
        headers["Content-Security-Policy"] = API_CSP
    # HSTS is ignored over plain HTTP and must never be sent there in a
    # way that locks out local dev; send it on HTTPS, or when the
    # operator asserts TLS termination in front (force_hsts, prod).
    if scheme == "https" or force_hsts:
        headers["Strict-Transport-Security"] = (
            "max-age=63072000; includeSubDomains"
        )
    if path.startswith(AUTH_PATH_PREFIX):
        # Credential responses (login body carries the bearer token)
        # must never be stored by any cache.
        headers["Cache-Control"] = "no-store"
    return headers


class SecurityHeadersMiddleware:
    """Setdefault security headers on every HTTP response."""

    def __init__(self, app: ASGIApp, *, force_hsts: bool = False) -> None:
        self.app = app
        self.force_hsts = force_hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message.get("type") == "http.response.start":
                raw: list[tuple[bytes, bytes]] = list(message.get("headers") or [])
                present = {name.lower() for name, _ in raw}
                # Never advertise the server stack.
                raw = [(n, v) for n, v in raw if n.lower() != b"server"]
                for name, value in security_headers(
                    path=str(scope.get("path") or ""),
                    scheme=str(scope.get("scheme") or "http"),
                    force_hsts=self.force_hsts,
                ).items():
                    if name.lower().encode() not in present:
                        raw.append((name.lower().encode(), value.encode()))
                message = {**message, "headers": raw}
            await send(message)

        await self.app(scope, receive, send_with_headers)


# (path prefix, methods or None for any, max requests, window seconds)
DEFAULT_AUTH_LIMITS: tuple[tuple[str, Optional[frozenset[str]], int, float], ...] = (
    # Password guessing: 10/min/IP is still generous for a human who
    # mistypes, ~24x stricter than the global 240/min budget.
    ("/api/v1/auth/login", frozenset({"POST"}), 10, 60.0),
    # Account-creation abuse / enumeration probing.
    ("/api/v1/auth/register", frozenset({"POST"}), 5, 60.0),
    # Public review links: password guessing (GET) + feedback spam (POST).
    ("/api/v1/collaboration/review/", None, 20, 60.0),
)

_MAX_TRACKED_KEYS = 10_000


class AuthRateLimitMiddleware:
    """Per-IP sliding-window limiter for credential-bearing endpoints.

    Returns ``429`` with ``Retry-After`` once a bucket is full.  Memory
    is bounded: expired timestamps are pruned on every hit and the key
    table is capped (oldest keys evicted) so an IP-spoofing flood
    cannot grow it without bound.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        limits: tuple[tuple[str, Optional[frozenset[str]], int, float], ...]
        = DEFAULT_AUTH_LIMITS,
        trust_proxy: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.app = app
        self.limits = limits
        self.trust_proxy = trust_proxy
        self._clock = clock
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def _client_ip(self, scope: Scope) -> str:
        if self.trust_proxy:
            for name, value in scope.get("headers") or []:
                if name.lower() == b"x-forwarded-for":
                    first = value.decode("latin-1").split(",")[0].strip()
                    if first:
                        return first
        client = scope.get("client")
        return str(client[0]) if client else "unknown"

    def _check(self, key: str, limit: int, window: float) -> Optional[float]:
        """Record a hit; return retry-after seconds if over the limit."""
        now = self._clock()
        if len(self._buckets) >= _MAX_TRACKED_KEYS and key not in self._buckets:
            # Evict fully-expired buckets first, then oldest-inserted.
            for stale in [k for k, b in self._buckets.items()
                          if not b or now - b[-1] > window]:
                del self._buckets[stale]
            while len(self._buckets) >= _MAX_TRACKED_KEYS:
                del self._buckets[next(iter(self._buckets))]
        bucket = self._buckets[key]
        while bucket and now - bucket[0] > window:
            bucket.popleft()
        if len(bucket) >= limit:
            return max(1.0, window - (now - bucket[0]))
        bucket.append(now)
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "")
        for prefix, methods, limit, window in self.limits:
            if path.startswith(prefix) and (methods is None or method in methods):
                retry_after = self._check(
                    f"{prefix}|{self._client_ip(scope)}", limit, window
                )
                if retry_after is not None:
                    body = json.dumps(
                        {"detail": "Too many attempts. Retry shortly."}
                    ).encode()
                    await send({
                        "type": "http.response.start",
                        "status": 429,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                            (b"retry-after", str(int(retry_after) + 1).encode()),
                        ],
                    })
                    await send({"type": "http.response.body", "body": body})
                    return
                break
        await self.app(scope, receive, send)


def validate_cors_origins(
    origins: list[str], *, environment: str, allow_credentials: bool = True
) -> list[str]:
    """Fail fast on credential-unsafe CORS configuration.

    ``main.py`` uses ``allow_credentials=True``; with that, a wildcard
    origin (or a plain-HTTP origin in production) would let any site
    ride a victim's cookie session.  ``config.py`` already rejects the
    wildcard in production; this helper covers every environment and
    the HTTP-in-prod case, and is cheap to call from ``main.py``.
    """
    env = environment.strip().lower()
    for origin in origins:
        if allow_credentials and origin.strip() == "*":
            raise ValueError(
                "Wildcard CORS origin is forbidden with allow_credentials=True"
            )
        if env in {"production", "prod"} and origin.startswith("http://"):
            host = origin.removeprefix("http://").split("/")[0].split(":")[0]
            if host not in {"localhost", "127.0.0.1"}:
                raise ValueError(
                    f"Plain-HTTP CORS origin not allowed in production: {origin}"
                )
    return origins


def install_security(app: Any, *, environment: str = "development") -> None:
    """Install headers + auth rate limiting (the 1-line wiring for main.py).

    In production HSTS is forced (TLS is expected to terminate at the
    app or its proxy).  Rate limiting is disabled under the test
    environment, mirroring the existing global limiter in ``main.py``,
    so the test suite's repeated logins are not throttled.
    """
    env = environment.strip().lower()
    if env not in {"test", "testing"}:
        app.add_middleware(AuthRateLimitMiddleware)
    app.add_middleware(
        SecurityHeadersMiddleware,
        force_hsts=env in {"production", "prod"},
    )
