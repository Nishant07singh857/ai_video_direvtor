import sys
from contextlib import asynccontextmanager
from pathlib import Path
_ROOT_DIR = Path(__file__).resolve().parent.parent.parent
_BACKEND_DIR = _ROOT_DIR / "backend"
for _path in [str(_ROOT_DIR), str(_BACKEND_DIR)]:
    if _path not in sys.path:
        sys.path.insert(0, _path)

import hmac
import time

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from app.core.config import settings
from app.core.logger import StructuredLogger, configure_logging, request_id_var, sanitize_request_id
from app.core.monitoring import metrics

configure_logging()
import logging
from app.api import auth, styles, rlhf

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Run safe idempotent startup work and keep shutdown explicit."""
    try:
        from app.services.render_presets import ensure_default_render_presets
        await ensure_default_render_presets()
    except Exception as exc:
        logger.warning("render preset seeding skipped: %s", exc)

    # Start autosave background service
    try:
        from app.services.autosave_service import get_autosave_service
        get_autosave_service().start()
    except Exception as exc:
        logger.warning("Autosave service failed to start: %s", exc)

    # Restart recovery: requeue media left UPLOADED/PROCESSING by a previous
    # process (and regenerate missing proxies/thumbnails) instead of leaving
    # it stuck until delete + re-upload. Runs in the background so boot is
    # not blocked; enqueue is deduplicated and analysis is idempotent.
    recovery_task = None
    if settings.MEDIA_RECOVERY_ON_STARTUP:
        async def _recover_media() -> None:
            try:
                from app.core.recovery import FailureRecoveryManager
                from app.services import media_pipeline

                summary = await media_pipeline.recover_stuck_media()
                if summary["scanned"] or summary["derivatives_queued"]:
                    logger.info("startup media recovery: %s", summary)
                cleaned = FailureRecoveryManager().cleanup_orphaned_temp_files()
                if cleaned["removed_files"]:
                    logger.info("startup temp cleanup: %s", cleaned)
            except Exception as exc:
                logger.warning("startup media recovery skipped: %s", exc)

        import asyncio

        recovery_task = asyncio.create_task(_recover_media())

    yield

    if recovery_task is not None and not recovery_task.done():
        recovery_task.cancel()

    # Shutdown autosave
    try:
        from app.services.autosave_service import get_autosave_service
        get_autosave_service().stop()
    except Exception:
        pass

    # Release pooled DB/Redis connections: aiosqlite pool threads are
    # non-daemon, so an undisposed engine keeps the process alive.
    try:
        from app.core import database
        await database.engine.dispose()
    except Exception:
        pass
    try:
        from app.core.redis import close_redis
        await close_redis()
    except Exception:
        pass



_ENV = settings.ENVIRONMENT.strip().lower()
_PROD_LIKE = _ENV in {"staging", "production", "prod"}
# Docs/OpenAPI are a full API map: off in staging/production (M-1).
app = FastAPI(
    title="AI Video Director API",
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url=None if _PROD_LIKE else "/docs",
    redoc_url=None if _PROD_LIKE else "/redoc",
    openapi_url=None if _PROD_LIKE else "/openapi.json",
)

ALLOWED_ORIGINS = settings.cors_origins
# Fail fast on credential-unsafe CORS in every environment (M-7:
# validate_cors_origins existed but was never called).
from app.core.security_headers import validate_cors_origins as _validate_cors
_validate_cors(ALLOWED_ORIGINS, environment=settings.ENVIRONMENT)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Range", "X-CSRF-Token", "Idempotency-Key"],
)
from app.core.security_headers import install_security
install_security(app, environment=settings.ENVIRONMENT,
                 trust_proxy=settings.TRUST_PROXY)

_request_logger = StructuredLogger("api.request")
# Global limit is Redis-backed (shared across workers) via
# app.core.rate_limit, with an in-process fallback while Redis is down.
from app.core.rate_limit import shared_rate_limiter as _rate_limiter
_RATE_WINDOW_SECONDS = 60.0
_RATE_LIMIT_MAX = 240
_CSRF_EXEMPT_PATHS = {
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/password-reset/request",
    "/api/v1/auth/password-reset/confirm",
}
import re as _re
# Only the public review-feedback POST is CSRF-exempt (it is token+password
# authenticated, no cookie session). The old startswith prefix exempted
# every future route under /collaboration/review/ too (M-10).
_CSRF_EXEMPT_RE = _re.compile(r"^/api/v1/collaboration/review/[^/]+/feedback$")
# Upload routes stream large bodies with their own caps; every other
# route gets the global JSON body cap (H-4).
_UPLOAD_PATH_RE = _re.compile(
    r"^/api/v1/projects/[^/]+/media(/uploads/[^/]+/chunk)?$"
)


# Probe/scrape paths: excluded from request metrics + access logs so health
# polling and Prometheus scrapes do not drown real traffic signals.
_PROBE_PATHS = {"/health", "/metrics", "/api/v1/health", "/api/v1/health/live",
                "/api/v1/health/ready", "/api/v1/health/db",
                "/api/v1/health/redis", "/api/v1/health/celery"}


def _error_response(status_code: int, detail, request_id: str,
                    headers: dict | None = None) -> JSONResponse:
    """Uniform error shape everywhere: {"detail": ..., "request_id": ...}.

    Exception headers (Retry-After on 429/503 queue caps, WWW-Authenticate
    on 401) must survive: rebuilding the response without them silently
    dropped the backpressure signal clients rely on.
    """
    merged = {**(headers or {}), "X-Request-ID": request_id}
    return JSONResponse(status_code=status_code,
                        content={"detail": detail, "request_id": request_id},
                        headers=merged)


_ABS_PATH_RE = _re.compile(r"(/(?:home|tmp|var|etc|usr|opt|data|srv|mnt|root)/[^\s'\"]*)")


def _sanitize_detail(status_code: int, detail):
    """Error-detail leak guard (M-6).

    Routes historically wrapped raw exceptions into
    HTTPException(detail=str(exc)), bypassing the generic 500 handler
    and leaking SQL/paths/FFmpeg stderr. Central rule: 500s are always
    generic (original logged server-side by the caller/handler), and
    absolute filesystem paths are stripped from any detail. 4xx and
    honest 501 capability messages keep their user-facing text.
    """
    if status_code == 500:
        return "Internal server error."
    if isinstance(detail, str):
        return _ABS_PATH_RE.sub("[path]", detail)
    return detail


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 500 and exc.detail != "Internal server error.":
        logger.warning("500 detail suppressed for %s %s: %s",
                       request.method, request.url.path, exc.detail)
    return _error_response(exc.status_code, _sanitize_detail(exc.status_code, exc.detail),
                           request_id_var.get() or sanitize_request_id(None),
                           headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"detail": jsonable_encoder(exc.errors()),
                 "request_id": request_id_var.get() or sanitize_request_id(None)},
    )


@app.middleware("http")
async def observability_and_security_middleware(request: Request, call_next):
    request_id = sanitize_request_id(request.headers.get("X-Request-ID"))
    token = request_id_var.set(request_id)
    request.state.request_id = request_id
    start = time.monotonic()
    is_probe = request.url.path in _PROBE_PATHS
    if not is_probe:
        metrics.inc_in_flight()
    try:
        response = await _dispatch(request, call_next, request_id)
    except SQLAlchemyError:
        # DB down / pool exhausted: honest 503, alert signal, no stack trace
        # or connection-string-bearing exception text to the client.
        _request_logger.exception(
            "dependency_down", "database error handling request",
            method=request.method, path=request.url.path, dependency="database")
        response = _error_response(503, "Database unavailable. Retry shortly.", request_id)
    except Exception:
        _request_logger.exception(
            "unhandled_exception", "unhandled exception handling request",
            method=request.method, path=request.url.path)
        response = _error_response(500, "Internal server error.", request_id)
    finally:
        if not is_probe:
            metrics.dec_in_flight()
    duration_ms = round((time.monotonic() - start) * 1000.0, 2)
    if not is_probe:
        route = getattr(request.scope.get("route"), "path", None)
        metrics.record_request(request.method, request.url.path,
                               response.status_code, duration_ms, route=route)
        if response.status_code >= 500:
            _request_logger.alert(
                "http_5xx", f"{request.method} {request.url.path}",
                method=request.method, path=request.url.path, route=route,
                status_code=response.status_code, duration_ms=duration_ms)
        else:
            _request_logger.info(
                f"{request.method} {request.url.path}",
                method=request.method, path=request.url.path, route=route,
                status_code=response.status_code, duration_ms=duration_ms)
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    request_id_var.reset(token)
    return response


async def _dispatch(request: Request, call_next, request_id: str):
    """Rate-limit + CSRF guards, then the real handler. May raise; caller maps."""
    env = settings.ENVIRONMENT.strip().lower()
    if env not in {"test", "testing"} and request.url.path not in _PROBE_PATHS:
        client_ip = request.client.host if request.client else "unknown"
        if settings.TRUST_PROXY:
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded.strip():
                client_ip = forwarded.split(",")[0].strip()
        retry_after = await _rate_limiter.check(
            f"global|{client_ip}", _RATE_LIMIT_MAX, _RATE_WINDOW_SECONDS
        )
        if retry_after is not None:
            metrics.record_rate_limited()
            _request_logger.warning(
                "rate limit exceeded", event="rate_limited",
                method=request.method, path=request.url.path)
            return _error_response(
                429, "Rate limit exceeded. Retry shortly.", request_id,
                headers={"Retry-After": str(int(retry_after) + 1)},
            )

    # Global body cap for non-upload routes (declared length checked
    # before the handler buffers/parses anything).
    if request.method in {"POST", "PUT", "PATCH"} and not _UPLOAD_PATH_RE.match(
        request.url.path
    ):
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > settings.MAX_JSON_BODY_BYTES:
                    return _error_response(
                        413, "Request body too large", request_id
                    )
            except ValueError:
                return _error_response(400, "Invalid Content-Length", request_id)

    # Double-submit CSRF guard for browser cookie-authenticated state mutations
    if (
        settings.CSRF_ENABLED
        and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.url.path not in _CSRF_EXEMPT_PATHS
        and not _CSRF_EXEMPT_RE.match(request.url.path)
        and request.cookies.get("access_token")
        and not request.headers.get("authorization")
    ):
        csrf_cookie = request.cookies.get("csrf_token") or ""
        csrf_header = request.headers.get("x-csrf-token") or ""
        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
            return _error_response(403, "CSRF token missing or invalid", request_id)

    return await call_next(request)


from app.api import billing
from app.api import collaboration
from app.api import compositing
from app.api import effects
from app.api import graphics
from app.api import image_editing
from app.api import media_management
from app.api import multicam
from app.api import screenplay
from app.api import admin, ai_director, analysis, editing, health, media, projects, rendering, search, styles, templates, rlhf, ai_critic, ai_memory, dataset_builder, ai_provider, audio_engine, model_training, social_ai
from app.api import errors
from app.api import color_grading as color_grading_api
from app.api import audio_mixer
from app.api import speed_ramp
from app.api import color_wheels, broll
from app.api import project_templates, batch_export
from app.api import chapters, thumbnail
from app.api import smart_cut
from app.api import voice_dubbing, content_calendar
from app.api import title_cards, script_to_video
from app.api import plugins, motion_tracking
from app.api import interchange, privacy
from app.api import perception
from app.api import auto_editor
from app.api import integrations
from app.api import utility

# Include all core routers
app.include_router(health.router, prefix="/api/v1", tags=["Health"])
app.include_router(auth.router, prefix="/api/v1", tags=["Auth"])
app.include_router(projects.router, prefix="/api/v1", tags=["Projects"])
app.include_router(media.router, prefix="/api/v1", tags=["Media"])
app.include_router(editing.router, prefix="/api/v1", tags=["Editing"])
app.include_router(rendering.router, prefix="/api/v1/rendering", tags=["Rendering"])
app.include_router(color_grading_api.router, prefix="/api/v1/color", tags=["Color Grading"])
app.include_router(search.router, prefix="/api/v1", tags=["Search"])
app.include_router(templates.router, prefix="/api/v1/templates", tags=["Templates"])
app.include_router(styles.router, prefix="/api/v1", tags=["Styles"])
app.include_router(rlhf.router, prefix="/api/v1/rlhf", tags=["Correction Log"])
app.include_router(rlhf.router, prefix="/api/v1/correction-log", tags=["Correction Log"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["Admin"])
app.include_router(analysis.router, prefix="/api/v1/analysis", tags=["Analysis"])
app.include_router(ai_director.router, prefix="/api/v1", tags=["AI Director"])
app.include_router(ai_critic.router, prefix="/api/v1/ai-critic", tags=["AI Critic"])
app.include_router(ai_memory.router, prefix="/api/v1/ai-memory", tags=["AI Memory"])
app.include_router(dataset_builder.router, prefix="/api/v1/dataset-builder", tags=["Dataset Builder"])
app.include_router(ai_provider.router, prefix="/api/v1/ai-provider", tags=["AI Provider"])
app.include_router(audio_engine.router, prefix="/api/v1/audio-engine", tags=["Audio Engine"])
app.include_router(model_training.router, prefix="/api/v1/model-training", tags=["Model Training"])
app.include_router(social_ai.router, prefix="/api/v1/social-ai", tags=["Social AI"])

app.include_router(billing.router, prefix="/api/v1/billing", tags=["Billing"])
app.include_router(collaboration.router, prefix="/api/v1/collaboration", tags=["Collaboration"])
app.include_router(compositing.router, prefix="/api/v1/compositing", tags=["Compositing"])
app.include_router(effects.router, prefix="/api/v1/effects", tags=["Effects"])
app.include_router(graphics.router, prefix="/api/v1/graphics", tags=["Graphics"])
app.include_router(image_editing.router, prefix="/api/v1/image-editing", tags=["Image Editing"])
app.include_router(media_management.router, prefix="/api/v1/media-management", tags=["Media Management"])
app.include_router(multicam.router, prefix="/api/v1/multicam", tags=["Multicam"])
app.include_router(screenplay.router, prefix="/api/v1/screenplay", tags=["Screenplay"])
app.include_router(errors.router, prefix="/api/v1/errors", tags=["Errors"])
app.include_router(audio_mixer.router, prefix='/api/v1/audio-mixer', tags=['Audio Mixer'])
app.include_router(speed_ramp.router, prefix='/api/v1/speed-ramp', tags=['Speed Ramp'])
app.include_router(color_wheels.router, prefix='/api/v1/color-wheels', tags=['Color Wheels'])
app.include_router(broll.router, prefix='/api/v1/broll', tags=['B-Roll'])
app.include_router(project_templates.router, prefix='/api/v1/project-templates', tags=['Project Templates'])
app.include_router(batch_export.router, prefix='/api/v1/batch-export', tags=['Batch Export'])
app.include_router(chapters.router, prefix='/api/v1/chapters', tags=['Chapters'])
app.include_router(thumbnail.router, prefix='/api/v1/thumbnail', tags=['Thumbnail'])
app.include_router(smart_cut.router, prefix='/api/v1/smart-cut', tags=['Smart Cut'])
app.include_router(voice_dubbing.router, prefix='/api/v1/voice-dubbing', tags=['Voice Dubbing'])
app.include_router(content_calendar.router, prefix='/api/v1/content-calendar', tags=['Content Calendar'])
app.include_router(title_cards.router, prefix='/api/v1/title-cards', tags=['Title Cards'])
app.include_router(script_to_video.router, prefix='/api/v1/script-to-video', tags=['Script to Video'])
app.include_router(plugins.router, prefix='/api/v1/plugins', tags=['Plugins'])
app.include_router(motion_tracking.router, prefix='/api/v1/motion-tracking', tags=['Motion Tracking'])
app.include_router(interchange.router, prefix='/api/v1/interchange', tags=['Interchange'])
app.include_router(privacy.router, prefix='/api/v1/privacy', tags=['Privacy'])
app.include_router(perception.router, prefix='/api/v1', tags=['Perception'])
app.include_router(auto_editor.router, prefix='/api/v1', tags=['Auto Pro Editor'])
app.include_router(integrations.router, prefix='/api/v1', tags=['Integrations'])
app.include_router(utility.router, prefix='/api/v1/utility', tags=['Utility Downloads'])

@app.get("/")
def root():
    return {"status": "ok", "message": "AI Video Director Engine Running"}

@app.get("/health")
async def health_check():
    """Root deep health: DB, disk, FFmpeg, Redis, Celery, queue depth.

    Always 200 with ``status`` healthy/degraded (existing consumers);
    ``/api/v1/health/ready`` is the 503-gating readiness probe.
    """
    from app.core.observability import (
        check_celery, check_database_standalone, check_disk, check_ffmpeg,
        check_redis, job_queue_depth,
    )

    db_check = await check_database_standalone()
    if _PROD_LIKE:
        # Public probe in prod: status only, no topology detail (M-1).
        return {"status": "healthy" if db_check["ok"] else "degraded"}
    disk_check = check_disk()
    ffmpeg_check = check_ffmpeg()
    redis_check = await check_redis()
    celery_check = await check_celery()
    queue_depth = await job_queue_depth() if db_check["ok"] else None
    overall = "healthy" if (db_check["ok"] and disk_check["ok"]) else "degraded"
    return {
        "status": overall,
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "checks": {
            "database": db_check,
            "disk": disk_check,
            "ffmpeg": ffmpeg_check,
            "redis": redis_check,
            "celery": celery_check,
            "job_queue": {"ok": queue_depth is not None, "depth": queue_depth},
        },
    }


@app.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
async def prometheus_metrics(request: Request):
    """Prometheus scrape target (route templates only, no ids/secrets).

    Queue depth is refreshed from the DB at scrape time; if the DB is down it
    is exported as unavailable rather than a fabricated zero.  The
    authenticated JSON view remains at /api/v1/admin/system/metrics.
    """
    if _PROD_LIKE:
        # Prometheus twin of the superuser-gated admin metrics: same gate
        # in staging/production (M-1). Dev/test stay open for local scrape.
        from app.core import database as _db
        from app.core.dependencies import get_current_user as _gcu

        try:
            _auth = request.headers.get("authorization") or ""
            _bearer = (
                _auth.split(" ", 1)[1].strip()
                if _auth.lower().startswith("bearer ")
                else None
            )
            async with _db.async_session_maker() as _session:
                _user = await _gcu(request, _bearer, _session)
            if not _user.is_superuser:
                raise ValueError("superuser required")
        except Exception:
            return PlainTextResponse("unauthorized", status_code=401)
    from app.core.observability import job_queue_depth

    metrics.set_queue_depth(await job_queue_depth())
    return PlainTextResponse(metrics.prometheus_text(),
                             media_type="text/plain; version=0.0.4; charset=utf-8")
