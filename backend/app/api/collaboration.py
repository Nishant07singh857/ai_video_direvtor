"""Collaboration API — Phase 30 & 31.

Endpoints:
  POST  /collaboration/projects/{project_id}/comments   — post a timestamped comment
  GET   /collaboration/projects/{project_id}/comments   — list all comments
  PATCH /collaboration/projects/{project_id}/comments/{comment_id} — update status
  DELETE /collaboration/projects/{project_id}/comments/{comment_id} — delete
"""

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User, Project
from app.models.review import ReviewComment, ReviewStatus

router = APIRouter()


# ── Schemas ────────────────────────────────────────────────────────────────────

class CommentIn(BaseModel):
    text: str
    timestamp_seconds: float = 0.0
    x_coord: Optional[float] = None
    y_coord: Optional[float] = None


class CommentStatusUpdate(BaseModel):
    status: ReviewStatus


class CommentOut(BaseModel):
    id: str
    project_id: str
    author: Optional[str]
    text: str
    timestamp_seconds: float
    status: str
    created_at: str

    class Config:
        from_attributes = True


# ── Helpers ────────────────────────────────────────────────────────────────────

async def _get_project_or_404(project_id: str, user_id, db: AsyncSession):
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


# ── Routes ─────────────────────────────────────────────────────────────────────

@router.post("/projects/{project_id}/comments", status_code=201)
async def post_comment(
    project_id: str,
    body: CommentIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_project_or_404(project_id, current_user.id, db)

    comment = ReviewComment(
        project_id=project_id,
        user_id=current_user.id,
        text=body.text,
        timestamp=body.timestamp_seconds,
        x_coord=body.x_coord,
        y_coord=body.y_coord,
        status=ReviewStatus.PENDING,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)

    return {
        "id": str(comment.id),
        "project_id": str(comment.project_id),
        "author": current_user.full_name or current_user.email,
        "text": comment.text,
        "timestamp_seconds": comment.timestamp or 0.0,
        "status": comment.status.value,
        "created_at": comment.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/comments")
async def list_comments(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_project_or_404(project_id, current_user.id, db)

    result = await db.execute(
        select(ReviewComment)
        .where(ReviewComment.project_id == project_id)
        .order_by(ReviewComment.timestamp)
    )
    comments = result.scalars().all()

    return [
        {
            "id": str(c.id),
            "project_id": str(c.project_id),
            "author": (
                current_user.full_name or current_user.email
                if str(c.user_id) == str(current_user.id) else "Collaborator"
            ),
            "text": c.text,
            "timestamp_seconds": c.timestamp or 0.0,
            "status": c.status.value,
            "created_at": c.created_at.isoformat(),
        }
        for c in comments
    ]


@router.patch("/projects/{project_id}/comments/{comment_id}")
async def update_comment_status(
    project_id: str,
    comment_id: str,
    body: CommentStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_project_or_404(project_id, current_user.id, db)

    result = await db.execute(
        select(ReviewComment).where(
            ReviewComment.id == comment_id,
            ReviewComment.project_id == project_id,
        )
    )
    comment = result.scalar_one_or_none()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")

    comment.status = body.status
    await db.commit()
    return {"id": str(comment.id), "status": comment.status.value}


@router.delete("/projects/{project_id}/comments/{comment_id}", status_code=204)
async def delete_comment(
    project_id: str,
    comment_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_project_or_404(project_id, current_user.id, db)

    result = await db.execute(
        select(ReviewComment).where(
            ReviewComment.id == comment_id,
            ReviewComment.project_id == project_id,
        )
    )
    comment = result.scalar_one_or_none()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")

    await db.delete(comment)
    await db.commit()
