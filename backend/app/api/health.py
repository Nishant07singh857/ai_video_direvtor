import os
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db

router = APIRouter()


@router.get("/health/live")
async def liveness_probe():
    """Kubernetes / Docker liveness probe."""
    return {"status": "alive", "app": settings.APP_NAME, "environment": settings.ENVIRONMENT}


@router.get("/health/ready")
async def readiness_probe(db: AsyncSession = Depends(get_db)):
    """Deployment readiness probe: verifies DB, writable media storage, and FFmpeg binary."""
    db_ok = False
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    storage_ok = False
    try:
        root = Path(settings.MEDIA_STORAGE_ROOT).resolve()
        root.mkdir(parents=True, exist_ok=True)
        probe_file = root / ".readiness_probe"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink(missing_ok=True)
        storage_ok = True
    except Exception:
        storage_ok = False

    ffmpeg_path = settings.FFMPEG_PATH or shutil.which("ffmpeg")
    ffmpeg_ok = bool(ffmpeg_path and os.path.isfile(ffmpeg_path))

    ready = db_ok and storage_ok
    payload = {
        "status": "ready" if ready else "not_ready",
        "checks": {
            "database": db_ok,
            "storage": storage_ok,
            "ffmpeg": ffmpeg_ok,
        },
        "environment": settings.ENVIRONMENT,
    }
    return JSONResponse(status_code=200 if ready else 503, content=payload)


@router.get("/health")
async def health_check(db: AsyncSession = Depends(get_db)):
    """Rich health check: DB ping, disk space, FFmpeg availability."""
    t0 = time.monotonic()

    # Database ping
    db_ok = False
    db_latency_ms = None
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
        db_latency_ms = round((time.monotonic() - t0) * 1000, 1)
    except Exception as exc:
        db_error = str(exc)

    # Disk space
    try:
        disk = shutil.disk_usage(".")
        disk_free_gb = round(disk.free / (1024 ** 3), 2)
        disk_total_gb = round(disk.total / (1024 ** 3), 2)
        disk_ok = disk_free_gb > 0.5
    except Exception:
        disk_free_gb = disk_total_gb = None
        disk_ok = False

    # FFmpeg available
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
        "timestamp": round(time.time(), 3),
    }


@router.get("/health/db")
async def db_health_check(db: AsyncSession = Depends(get_db)):
    try:
        result = await db.execute(text("SELECT 1"))
        result.scalar_one()
        return {"status": "healthy", "database": "connected"}
    except Exception:
        return {"status": "unhealthy", "database": "disconnected", "error": "database unavailable"}


@router.get("/health/redis")
async def redis_health_check():
    """Check Redis connectivity — returns unhealthy gracefully if not configured."""
    try:
        import redis.asyncio as aioredis
        from app.core.config import settings
        redis_url = getattr(settings, "REDIS_URL", None)
        if not redis_url:
            return {"status": "unhealthy", "redis": "not configured"}
        r = aioredis.from_url(redis_url, socket_connect_timeout=0.35, socket_timeout=0.5)
        await r.ping()
        await r.close()
        return {"status": "healthy", "redis": "connected"}
    except Exception:
        return {"status": "unhealthy", "redis": "unavailable"}