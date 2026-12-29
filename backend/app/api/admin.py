"""Admin / Operations API: Real DB stats, live metrics, stale-job recovery, and backups.

System-wide endpoints (stats, metrics, queues, deployment-check, eval,
benchmark, recover) are superuser-only: they expose global counts/config
and trigger expensive or state-mutating work. Per-project backup/restore
and the project list stay owner-scoped for regular users.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.backup import DatabaseBackupManager
from app.core.database import get_db
from app.core.dependencies import get_current_user, get_owned_project, require_superuser
from app.core.monitoring import metrics
from app.core.recovery import FailureRecoveryManager
from app.models import MediaAsset, Project, RenderJob, RenderJobStatus, User
from app.models.error_event import ErrorEvent

router = APIRouter(prefix="/system", tags=["admin"])
backup_manager = DatabaseBackupManager()
recovery_manager = FailureRecoveryManager()


class RestoreBackupRequest(BaseModel):
    filename: str


@router.get("/stats")
async def get_system_stats(
    current_user: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
):
    user_count = (await db.execute(select(func.count(User.id)))).scalar() or 0
    project_count = (
        await db.execute(select(func.count(Project.id)).where(Project.user_id == current_user.id))
    ).scalar() or 0
    media_bytes = (
        await db.execute(
            select(func.coalesce(func.sum(MediaAsset.file_size), 0))
            .join(Project, Project.id == MediaAsset.project_id)
            .where(Project.user_id == current_user.id)
        )
    ).scalar() or 0
    active_jobs = (
        await db.execute(
            select(func.count(RenderJob.id))
            .join(Project, Project.id == RenderJob.project_id)
            .where(
                Project.user_id == current_user.id,
                RenderJob.status.in_([RenderJobStatus.QUEUED, RenderJobStatus.RUNNING]),
            )
        )
    ).scalar() or 0
    open_errors = (
        await db.execute(select(func.count(ErrorEvent.id)).where(ErrorEvent.resolved.is_(False)))
    ).scalar() or 0

    return {
        "user_count": user_count if current_user.is_superuser else 1,
        "project_count": project_count,
        "active_jobs": active_jobs,
        "storage_used_bytes": media_bytes,
        "open_errors": open_errors,
        "status": "healthy",
    }


@router.get("/metrics")
async def get_runtime_metrics(current_user: User = Depends(require_superuser)):
    return metrics.snapshot()


@router.get("/metrics/prometheus", response_class=PlainTextResponse)
async def get_prometheus_metrics(current_user: User = Depends(require_superuser)):
    return metrics.prometheus_text()


@router.post("/recover")
async def recover_stalled_jobs_and_temps(
    stale_minutes: int = Query(30, ge=1, le=1440),
    current_user: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
):
    jobs_res = await recovery_manager.recover_stalled_jobs(db, stale_minutes=stale_minutes)
    temp_res = recovery_manager.cleanup_orphaned_temp_files()
    return {"status": "ok", **jobs_res, **temp_res}


@router.post("/projects/{project_id}/backup")
async def create_project_backup(
    project_id: UUID,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    return await backup_manager.backup_project(db, project)


@router.post("/backup/{project_id}")
async def create_project_backup_alias(
    project_id: UUID,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    return await backup_manager.backup_project(db, project)


@router.get("/projects/{project_id}/backups")
async def list_project_backups(
    project_id: UUID,
    project: Project = Depends(get_owned_project),
):
    return {"backups": backup_manager.list_backups(project.id)}


@router.post("/projects/{project_id}/restore")
async def restore_project_backup(
    project_id: UUID,
    body: RestoreBackupRequest,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    return await backup_manager.restore_full_project(db, project.user_id, body.filename, target_project=project)


@router.post("/restore")
async def restore_deleted_project_backup(
    body: RestoreBackupRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Restore a full project archive (including deleted project row + media files) owned by caller."""
    return await backup_manager.restore_full_project(db, current_user.id, body.filename)


@router.get("/projects")
async def list_admin_projects(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Paginated: superuser scope is every project in the system.
    stmt = (
        select(Project)
        if current_user.is_superuser
        else select(Project).where(Project.user_id == current_user.id)
    )
    total = (await db.execute(
        select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(
        stmt.order_by(Project.created_at.desc()).limit(limit).offset(offset)
    )).scalars().all()
    return {
        "total": total, "limit": limit, "offset": offset,
        "projects": [
            {"id": str(p.id), "name": p.name, "platform": p.platform, "status": str(p.status.value if hasattr(p.status, "value") else p.status)}
            for p in rows
        ]
    }


@router.get("/eval")
async def run_system_ai_eval(current_user: User = Depends(require_superuser)):
    from app.services.evaluation import get_ai_evaluator
    return get_ai_evaluator().run_regression_suite()


@router.get("/audit-log")
async def get_security_audit_log(
    current_user: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
):
    """Superuser-only recent error and security audit events."""
    rows = (
        await db.execute(
            select(ErrorEvent).order_by(ErrorEvent.created_at.desc()).limit(50)
        )
    ).scalars().all()
    return {
        "events": [
            {
                "id": str(ev.id),
                "event_type": ev.event_type.value if hasattr(ev.event_type, "value") else str(ev.event_type),
                "message": ev.error_message,
                "resolved": ev.resolved,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in rows
        ]
    }


@router.get("/queues")
async def get_worker_queue_topology(current_user: User = Depends(require_superuser)):
    """Inspect separated Celery worker queue topology and task routing (Phase 47)."""
    from app.workers import WORKER_QUEUE_TOPOLOGY, celery_app
    from app.core.config import settings

    return {
        "celery_enabled": bool(settings.CELERY_ENABLED),
        "default_queue": celery_app.conf.task_default_queue,
        "queues": WORKER_QUEUE_TOPOLOGY,
        "task_routes": celery_app.conf.task_routes,
    }


@router.get("/deployment-check")
async def get_deployment_readiness(current_user: User = Depends(require_superuser)):
    """Audit runtime environment and production readiness checks (Phase 48)."""
    from app.core.config import settings

    return settings.validate_production_config()


@router.get("/benchmark")
async def run_system_performance_benchmark(current_user: User = Depends(require_superuser)):
    """Execute on-demand multi-scale timeline compiler & AI throughput benchmark (Phase 43)."""
    from app.services.performance_suite import run_performance_benchmark

    return run_performance_benchmark()
