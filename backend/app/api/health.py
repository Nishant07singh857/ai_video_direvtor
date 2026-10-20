import os
import shutil
import time

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from app.core.config import settings
from app.core.database import get_db

router = APIRouter()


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
    except Exception as e:
        return {"status": "unhealthy", "database": "disconnected", "error": str(e)}


@router.get("/health/redis")
async def redis_health_check():
    """Check Redis connectivity — returns unhealthy gracefully if not configured."""
    try:
        import redis.asyncio as aioredis
        from app.core.config import settings
        redis_url = getattr(settings, "REDIS_URL", None)
        if not redis_url:
            return {"status": "unhealthy", "redis": "not configured"}
        r = aioredis.from_url(redis_url, socket_connect_timeout=1)
        await r.ping()
        await r.close()
        return {"status": "healthy", "redis": "connected"}
    except Exception as exc:
        return {"status": "unhealthy", "redis": str(exc)}