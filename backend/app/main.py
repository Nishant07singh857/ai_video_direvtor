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
import uuid as _uuid
from collections import defaultdict, deque

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.core.logger import StructuredLogger
from app.core.monitoring import metrics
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

    yield

    # Shutdown autosave
    try:
        from app.services.autosave_service import get_autosave_service
        get_autosave_service().stop()
    except Exception:
        pass



app = FastAPI(title="AI Video Director API", version="1.0.0", lifespan=lifespan)

ALLOWED_ORIGINS = settings.cors_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Range", "X-CSRF-Token"],
)

_request_logger = StructuredLogger("api.request")
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)
_RATE_WINDOW_SECONDS = 60.0
_RATE_LIMIT_MAX = 240
_CSRF_EXEMPT_PATHS = {"/api/v1/auth/login", "/api/v1/auth/register"}


@app.middleware("http")
async def observability_and_security_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or _uuid.uuid4().hex[:12]
    start = time.monotonic()

    env = settings.ENVIRONMENT.strip().lower()
    if env not in {"test", "testing"} and request.url.path != "/health":
        client_ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        bucket = _rate_buckets[client_ip]
        while bucket and now - bucket[0] > _RATE_WINDOW_SECONDS:
            bucket.popleft()
        if len(bucket) >= _RATE_LIMIT_MAX:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Retry shortly."},
                headers={"X-Request-ID": request_id},
            )
        bucket.append(now)

    # Double-submit CSRF guard for browser cookie-authenticated state mutations
    if (
        settings.CSRF_ENABLED
        and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.url.path not in _CSRF_EXEMPT_PATHS
        and not request.url.path.startswith("/api/v1/collaboration/review/")
        and request.cookies.get("access_token")
        and not request.headers.get("authorization")
    ):
        csrf_cookie = request.cookies.get("csrf_token") or ""
        csrf_header = request.headers.get("x-csrf-token") or ""
        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
            return JSONResponse(
                status_code=403,
                content={"detail": "CSRF token missing or invalid"},
                headers={"X-Request-ID": request_id},
            )

    response = await call_next(request)
    duration_ms = round((time.monotonic() - start) * 1000.0, 2)

    metrics.record_request(request.method, request.url.path, response.status_code, duration_ms)
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")

    if request.url.path != "/health":
        _request_logger.info(
            f"{request.method} {request.url.path}",
            request_id=request_id,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )
    return response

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

@app.get("/")
def root():
    return {"status": "ok", "message": "AI Video Director Engine Running"}

@app.get("/health")
async def health_check():
    """Root health check with db, disk, and ffmpeg checks."""
    import os, shutil, time
    from sqlalchemy import text
    from app.core.database import async_session_maker

    t0 = time.monotonic()
    db_ok = False
    db_latency_ms = None
    try:
        async with async_session_maker() as session:
            await session.execute(text("SELECT 1"))
            db_ok = True
            db_latency_ms = round((time.monotonic() - t0) * 1000, 1)
    except Exception:
        pass

    try:
        disk = shutil.disk_usage(".")
        disk_free_gb = round(disk.free / (1024 ** 3), 2)
        disk_total_gb = round(disk.total / (1024 ** 3), 2)
        disk_ok = disk_free_gb > 0.5
    except Exception:
        disk_free_gb = disk_total_gb = None
        disk_ok = False

    ffmpeg_path = shutil.which("ffmpeg")
    ffmpeg_ok = ffmpeg_path is not None and os.path.isfile(ffmpeg_path)

    overall = "healthy" if (db_ok and disk_ok) else "degraded"
    return {
        "status": overall,
        "app": settings.APP_NAME,
        "version": "0.1.0",
        "checks": {
            "database": {"ok": db_ok, "latency_ms": db_latency_ms},
            "disk": {"free_gb": disk_free_gb, "total_gb": disk_total_gb, "ok": disk_ok},
            "ffmpeg": {"ok": ffmpeg_ok, "path": ffmpeg_path},
        },
    }
