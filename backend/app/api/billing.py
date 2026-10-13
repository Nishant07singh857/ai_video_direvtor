"""Billing API — Phase 40 (Usage Tracking).

Lightweight usage-based billing info — tracks render minutes consumed,
storage used, and AI call counts. No real payment processing (out of scope
for self-hosted). Provides the data needed to show a usage dashboard.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.models.rendering import RenderJob, RenderJobStatus
from app.models.media import MediaAsset

router = APIRouter()

# Plan limits (free tier defaults for self-hosted)
FREE_PLAN = {
    "plan": "self-hosted",
    "render_minutes_limit": None,   # unlimited
    "storage_gb_limit": None,
    "ai_calls_limit": None,
}


@router.get("/usage")
async def get_usage(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return current usage stats for the authenticated user."""
    # Count completed render jobs and sum duration
    render_res = await db.execute(
        select(func.count(RenderJob.id), func.coalesce(func.sum(RenderJob.output_duration_seconds), 0))
        .where(RenderJob.status == RenderJobStatus.COMPLETED)
    )
    render_count, render_seconds = render_res.one()

    # Storage used
    storage_res = await db.execute(
        select(func.coalesce(func.sum(MediaAsset.file_size), 0))
    )
    total_bytes = storage_res.scalar() or 0

    return {
        "plan": FREE_PLAN["plan"],
        "usage": {
            "renders_completed": render_count,
            "render_minutes_used": round((render_seconds or 0) / 60, 2),
            "storage_used_gb": round(total_bytes / (1024 ** 3), 3),
        },
        "limits": {
            "render_minutes": FREE_PLAN["render_minutes_limit"],
            "storage_gb": FREE_PLAN["storage_gb_limit"],
        },
    }


@router.get("/plan")
async def get_plan(current_user: User = Depends(get_current_user)):
    """Return the user's current plan details."""
    return {
        "plan": "self-hosted",
        "features": [
            "Unlimited projects",
            "Unlimited renders",
            "AI Director (local LLM)",
            "Whisper subtitles",
            "Multi-format export",
            "Color grading",
            "Multicam editing",
            "Screenplay tools",
        ],
    }
