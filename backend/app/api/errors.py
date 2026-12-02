"""Error Event API — Phase 25 (Continuous Learning & Error Diagnostics)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import Project, User
from app.models.error_event import ErrorEvent, ErrorEventType

router = APIRouter()


class CreateErrorEventRequest(BaseModel):
    error_type: str = Field(..., description="Error event type: render_failure, ffmpeg_error, user_correction, api_error")
    message: str = Field(..., description="Descriptive error message")
    context_json: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Metadata / context dictionary")
    clip_id: Optional[str] = Field(None, description="Optional associated clip ID")
    project_id: Optional[UUID] = Field(None, description="Optional associated project UUID")
    suggested_fix: Optional[str] = Field(None, description="Optional suggested fix or resolution")


class SuggestFixRequest(BaseModel):
    error_type: str = Field(..., description="Type of error")
    error_msg: Optional[str] = Field(None, description="Error message or traceback")
    error_message: Optional[str] = Field(None, description="Alternative error message field")

    @property
    def message(self) -> str:
        return self.error_msg or self.error_message or ""


def _event_to_dict(ev: ErrorEvent) -> Dict[str, Any]:
    return {
        "id": str(ev.id),
        "project_id": str(ev.project_id) if ev.project_id else None,
        "event_type": ev.event_type.value if hasattr(ev.event_type, "value") else str(ev.event_type),
        "error_message": ev.error_message,
        "message": ev.error_message,
        "context_json": ev.context_json or {},
        "suggested_fix": ev.suggested_fix,
        "resolved": ev.resolved,
        "created_at": ev.created_at.isoformat() if ev.created_at else None,
    }


async def _owned_project_ids(db: AsyncSession, user: User) -> List[UUID]:
    return list(
        (await db.execute(select(Project.id).where(Project.user_id == user.id))).scalars().all()
    )


def _visibility_filter(owned_ids: List[UUID]):
    if owned_ids:
        return or_(ErrorEvent.project_id.is_(None), ErrorEvent.project_id.in_(owned_ids))
    return ErrorEvent.project_id.is_(None)


@router.post("", summary="Log new error event", status_code=status.HTTP_200_OK)
@router.post("/", include_in_schema=False, status_code=status.HTTP_200_OK)
async def log_error_event(
    body: CreateErrorEventRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if body.project_id is not None:
        proj = (
            await db.execute(
                select(Project).where(Project.id == body.project_id, Project.user_id == current_user.id)
            )
        ).scalar_one_or_none()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

    try:
        ev_type = ErrorEventType(body.error_type.lower())
    except ValueError:
        matching = [e for e in ErrorEventType if e.value.lower() == body.error_type.lower()]
        if matching:
            ev_type = matching[0]
        else:
            valid_types = [e.value for e in ErrorEventType]
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid error_type '{body.error_type}'. Must be one of {valid_types}",
            )

    ctx = dict(body.context_json or {})
    if body.clip_id:
        ctx["clip_id"] = str(body.clip_id)

    new_event = ErrorEvent(
        id=uuid.uuid4(),
        project_id=body.project_id,
        event_type=ev_type,
        error_message=body.message,
        context_json=ctx,
        suggested_fix=body.suggested_fix,
        resolved=False,
    )
    db.add(new_event)
    await db.commit()
    await db.refresh(new_event)

    return _event_to_dict(new_event)


@router.get("/stats", summary="Error count by type in last 7 days")
async def get_error_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    owned_ids = await _owned_project_ids(db, current_user)
    cutoff = datetime.now(UTC) - timedelta(days=7)
    stmt = (
        select(ErrorEvent.event_type, func.count(ErrorEvent.id))
        .where(ErrorEvent.created_at >= cutoff, _visibility_filter(owned_ids))
        .group_by(ErrorEvent.event_type)
    )
    rows = (await db.execute(stmt)).all()

    stats = {e.value: 0 for e in ErrorEventType}
    total = 0
    for event_type, count in rows:
        key = event_type.value if hasattr(event_type, "value") else str(event_type)
        stats[key] = count
        total += count

    return {
        "period_days": 7,
        "since": cutoff.isoformat(),
        "total_errors": total,
        "by_type": stats,
    }


@router.get("", summary="List error events")
@router.get("/", include_in_schema=False)
async def list_error_events(
    limit: int = Query(50, ge=1, le=500),
    error_type: Optional[str] = Query(None, description="Optional filter by error_type"),
    resolved: Optional[bool] = Query(None, description="Optional filter by resolved flag"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    owned_ids = await _owned_project_ids(db, current_user)
    stmt = select(ErrorEvent).where(_visibility_filter(owned_ids))

    if error_type:
        try:
            ev_type = ErrorEventType(error_type.lower())
            stmt = stmt.where(ErrorEvent.event_type == ev_type)
        except ValueError:
            return []

    if resolved is not None:
        stmt = stmt.where(ErrorEvent.resolved == resolved)

    stmt = stmt.order_by(ErrorEvent.created_at.desc()).limit(limit)
    events = (await db.execute(stmt)).scalars().all()
    return [_event_to_dict(e) for e in events]


@router.post("/suggest-fix", summary="Suggest fix for an error using RLHF learning loop")
async def suggest_error_fix(
    body: SuggestFixRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    from app.services.rlhf_learning_loop import suggest_fix
    suggestion = await suggest_fix(error_type=body.error_type, error_msg=body.message)
    return {"suggestion": suggestion}


@router.get("/{event_id}", summary="Get single error event")
async def get_error_event(
    event_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        ev_uuid = UUID(str(event_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid event_id UUID") from exc

    owned_ids = await _owned_project_ids(db, current_user)
    event = (
        await db.execute(
            select(ErrorEvent).where(ErrorEvent.id == ev_uuid, _visibility_filter(owned_ids))
        )
    ).scalar_one_or_none()
    if not event:
        raise HTTPException(status_code=404, detail=f"Error event {event_id} not found")

    return _event_to_dict(event)


@router.post("/{event_id}/resolved", summary="Mark error event as resolved")
async def resolve_error_event(
    event_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        ev_uuid = UUID(str(event_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid event_id UUID") from exc

    owned_ids = await _owned_project_ids(db, current_user)
    event = (
        await db.execute(
            select(ErrorEvent).where(ErrorEvent.id == ev_uuid, _visibility_filter(owned_ids))
        )
    ).scalar_one_or_none()
    if not event:
        raise HTTPException(status_code=404, detail=f"Error event {event_id} not found")

    event.resolved = True
    await db.commit()
    await db.refresh(event)
    return _event_to_dict(event)
