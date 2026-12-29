"""Health, liveness and readiness probes.

Semantics (kept stable for existing consumers):
- ``GET /health/live``  -- process is up; never touches dependencies.
- ``GET /health/ready`` -- traffic gate: 200 only when DB + writable storage
  (and Celery workers, when Celery is enabled) are usable; otherwise 503.
  FFmpeg/Redis are reported but do not gate when Celery is disabled (sync
  fallback); a missing FFmpeg degrades renders, not API availability.
- ``GET /health``       -- deep informational report (DB, disk, FFmpeg, Redis,
  Celery, job-queue depth); always 200, ``status`` carries healthy/degraded.
- ``GET /health/db|redis|celery`` -- single-dependency probes; 503 when a
  *required* dependency is unhealthy so external monitors can alert on
  status code.  Redis is required only when Celery is enabled; with the
  sync fallback it is optional, so a missing Redis reports
  ``degraded_optional`` with 200 instead of a misleading red "unhealthy".
  Database payloads carry the actual ``database_type``/``database_label``
  (SQLite local vs PostgreSQL) -- never a hardcoded label.

No payload ever contains connection strings, exception text or absolute
filesystem paths.  Probes fail fast (short timeouts, no retries) -- a health
check that retries masks outages and piles load onto a struggling dependency.
"""

import os
import shutil
import time
from typing import Any, Dict, Union

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.observability import (
    check_celery,
    check_database,
    check_ffmpeg,
    check_redis,
    check_storage_writable,
    job_queue_depth,
)

router = APIRouter()


def _prod_like() -> bool:
    return settings.ENVIRONMENT.strip().lower() in {"staging", "production", "prod"}


@router.get("/health/live")
async def liveness_probe() -> Dict[str, Any]:
    """Kubernetes / Docker liveness probe."""
    if _prod_like():
        return {"status": "alive"}
    return {"status": "alive", "app": settings.APP_NAME, "environment": settings.ENVIRONMENT}


@router.get("/health/ready")
async def readiness_probe(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    """Deployment readiness probe: DB, writable storage, FFmpeg, Redis, Celery."""
    db_check = await check_database(db)
    storage_ok = check_storage_writable()
    ffmpeg_check = check_ffmpeg()
    redis_check = await check_redis()
    celery_check = await check_celery()

    ready = bool(db_check["ok"] and storage_ok)
    if settings.CELERY_ENABLED:
        # With workers expected, no live worker (or its Redis broker) means
        # queued jobs would silently pile up -- not ready.
        ready = ready and bool(celery_check["ok"]) and bool(redis_check["ok"])
    if _prod_like():
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "not_ready"},
        )
    payload = {
        "status": "ready" if ready else "not_ready",
        "checks": {
            "database": db_check["ok"],
            "storage": storage_ok,
            "ffmpeg": ffmpeg_check["ok"],
            "redis": redis_check["ok"],
            "celery": celery_check["ok"],
        },
        "checks_detail": {
            "database": db_check,
            "ffmpeg": ffmpeg_check,
            "redis": redis_check,
            "celery": celery_check,
        },
        "environment": settings.ENVIRONMENT,
    }
    return JSONResponse(status_code=200 if ready else 503, content=payload)


@router.get("/health")
async def health_check(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """Rich health check: DB ping, disk space, FFmpeg, Redis, Celery, queue depth."""
    db_check = await check_database(db)
    db_ok = bool(db_check["ok"])
    db_latency_ms: Union[float, None] = db_check["latency_ms"]

    # Disk space (informational only, Gap 3): measured on the media volume,
    # NOT the process CWD, and a small/full disk no longer flips the whole
    # status to "degraded" -- readiness (storage writability) is the gate.
    # The old CWD + >0.5GB rule made test_health_check depend on the host disk.
    try:
        disk = shutil.disk_usage(settings.MEDIA_STORAGE_ROOT)
        disk_free_gb = round(disk.free / (1024 ** 3), 2)
        disk_total_gb = round(disk.total / (1024 ** 3), 2)
        disk_ok = disk_free_gb > 0.5
    except Exception:
        disk_free_gb = disk_total_gb = None  # type: ignore[assignment]
        disk_ok = False

    ffmpeg_check = check_ffmpeg()
    ffmpeg_path = settings.FFMPEG_PATH or shutil.which("ffmpeg")
    redis_check = await check_redis()
    celery_check = await check_celery()
    queue_depth = await job_queue_depth(db) if db_ok else None

    overall = "healthy" if db_ok else "degraded"  # disk_ok reported, not gating (see above)
    if _prod_like():
        return {"status": overall}

    return {
        "status": overall,
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "checks": {
            "database": {"ok": db_ok, "latency_ms": db_latency_ms,
                         "database_type": db_check.get("database_type"),
                         "database_label": db_check.get("database_label")},
            "disk": {"free_gb": disk_free_gb, "total_gb": disk_total_gb, "ok": disk_ok},
            # Basename only: absolute paths are needless information disclosure.
            "ffmpeg": {"ok": ffmpeg_check["ok"],
                       "path": os.path.basename(ffmpeg_path) if ffmpeg_path else None},
            "redis": redis_check,
            "celery": celery_check,
            "job_queue": {"ok": queue_depth is not None, "depth": queue_depth},
        },
        "timestamp": round(time.time(), 3),
    }


@router.get("/health/db")
async def db_health_check(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    check = await check_database(db)
    label = {"database_type": check.get("database_type"),
             "database_label": check.get("database_label")}
    if check["ok"]:
        return JSONResponse(status_code=200,
                            content={"status": "healthy", "database": "connected",
                                     "latency_ms": check["latency_ms"], **label})
    return JSONResponse(status_code=503,
                        content={"status": "unhealthy", "database": "disconnected",
                                 "error": "database unavailable", **label})


@router.get("/health/redis")
async def redis_health_check() -> JSONResponse:
    """Redis probe: 503 only when Redis is required (Celery on) and down.

    Optional Redis (Celery off / sync fallback) down is
    ``degraded_optional`` with 200 -- visible, but not an outage.
    """
    check = await check_redis()
    healthy = bool(check["ok"])
    optional = bool(check.get("optional", not settings.CELERY_ENABLED))
    if healthy:
        status, code = "healthy", 200
    elif optional:
        status, code = "degraded_optional", 200
    else:
        status, code = "unhealthy", 503
    return JSONResponse(
        status_code=code,
        content={"status": status, "redis": check["status"],
                 "required": not optional, "optional": optional,
                 "detail": check.get("detail")},
    )


@router.get("/health/celery")
async def celery_health_check() -> JSONResponse:
    """Celery worker probe; ``disabled`` (sync fallback) is healthy-by-design."""
    check = await check_celery()
    healthy = bool(check["ok"])
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "healthy" if healthy else "unhealthy",
                 "celery": check["status"]},
    )
