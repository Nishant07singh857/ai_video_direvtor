"""Admin / Operations system statistics API (backed by real database queries)."""

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import MediaAsset, Project, RenderJob, RenderJobStatus, User
from app.models.error_event import ErrorEvent

router = APIRouter(prefix="/system", tags=["admin"])


@router.get("/stats")
async def get_system_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return real database counts for projects, media, render jobs, and unresolved errors."""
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
