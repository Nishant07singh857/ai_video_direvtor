"""Perception API: opt-in YOLO + OCR + Whisper storyline evidence.

Auth + ownership follow the ai_director/analysis patterns: every route
requires an authenticated user and a project they own (404 otherwise, so
other users' projects are indistinguishable from missing ones).

``POST .../perception/run`` returns an honest 501 when perception is
disabled or its optional dependencies are not installed -- it never
fabricates detections.  Reading stored events/summary works regardless.
"""

import asyncio
import uuid as _uuid
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, get_owned_project
from app.models import MediaAsset, PerceptionEvent, Project, User
from app.services.perception_service import (
    PerceptionService,
    PerceptionUnavailable,
    build_perception_summary,
    get_perception_service,
    perception_status,
    serialize_event,
)

router = APIRouter()


class PerceptionRunRequest(BaseModel):
    media_asset_id: Optional[UUID] = None
    # Subset of object_detection / ocr_text / transcript (alias: dialogue).
    # Omitted = all three.
    kinds: Optional[list[str]] = Field(default=None)
    # True = queue as background job, poll GET .../perception/jobs/{job_id}
    background: bool = False


@router.get("/perception/status")
async def perception_status_route(
    current_user: User = Depends(get_current_user),
):
    """What perception routes are actually available + how to enable rest."""
    return perception_status()


_perception_jobs: dict[str, dict] = {}


async def _run_perception_job(job_id, project_id, asset_ids, kinds):
    from app.core.database import async_session_maker
    job = _perception_jobs[job_id]
    job["status"] = "running"
    try:
        async with async_session_maker() as db:
            project = await db.get(Project, project_id)
            service = get_perception_service()
            results = []
            for aid in asset_ids:
                asset = await db.get(MediaAsset, aid)
                if asset is not None:
                    results.append(await service.run_perception(db, project, asset, kinds))
            job.update(status="completed", runs=results,
                       total_events_created=sum(r["total_events_created"] for r in results))
    except Exception as exc:  # honest failure, never fake success
        job.update(status="failed", error=str(exc))


@router.get("/projects/{project_id}/perception/jobs/{job_id}")
async def perception_job_status(project_id: UUID, job_id: str,
                                current_user: User = Depends(get_current_user),
                                db: AsyncSession = Depends(get_db)):
    await get_owned_project(project_id, db, current_user)
    job = _perception_jobs.get(job_id)
    if job is None or job["project_id"] != str(project_id):
        raise HTTPException(status_code=404, detail="Perception job not found")
    return job


@router.post("/projects/{project_id}/perception/run")
async def run_perception(
    project_id: UUID,
    request: PerceptionRunRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    service: PerceptionService = Depends(get_perception_service),
):
    """Run perception for one media asset, or every asset in the project."""
    project: Project = await get_owned_project(project_id, db, current_user)

    if request.media_asset_id is not None:
        media = (
            await db.execute(
                select(MediaAsset).where(
                    MediaAsset.id == request.media_asset_id,
                    MediaAsset.project_id == project.id,
                )
            )
        ).scalar_one_or_none()
        if media is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Media asset not found in this project",
            )
        assets = [media]
    else:
        assets = list((
            await db.execute(
                select(MediaAsset)
                .where(MediaAsset.project_id == project.id)
                .order_by(MediaAsset.created_at)
            )
        ).scalars().all())
        if not assets:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project has no media assets to run perception on",
            )

    if request.background:
        job_id = str(_uuid.uuid4())
        _perception_jobs[job_id] = {"job_id": job_id, "project_id": str(project.id),
                                    "status": "queued", "runs": [],
                                    "total_events_created": 0, "error": None}
        asyncio.create_task(_run_perception_job(
            job_id, project.id, [a.id for a in assets], request.kinds))
        return {"project_id": str(project.id), "job_id": job_id,
                "status": "queued", "runs": [], "total_events_created": 0}
    results = []
    try:
        for asset in assets:
            results.append(
                await service.run_perception(db, project, asset, request.kinds)
            )
    except PerceptionUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    return {
        "project_id": str(project.id),
        "runs": results,
        "total_events_created": sum(r["total_events_created"] for r in results),
    }


@router.get("/projects/{project_id}/perception/events")
async def list_perception_events(
    project_id: UUID,
    kind: Optional[str] = Query(default=None),
    media_asset_id: Optional[UUID] = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stored perception events for an owned project, in timeline order."""
    project: Project = await get_owned_project(project_id, db, current_user)

    query = select(PerceptionEvent).where(PerceptionEvent.project_id == project.id)
    count_query = select(func.count(PerceptionEvent.id)).where(
        PerceptionEvent.project_id == project.id
    )
    if kind:
        query = query.where(PerceptionEvent.kind == kind)
        count_query = count_query.where(PerceptionEvent.kind == kind)
    if media_asset_id:
        query = query.where(PerceptionEvent.media_asset_id == media_asset_id)
        count_query = count_query.where(
            PerceptionEvent.media_asset_id == media_asset_id
        )

    total = (await db.execute(count_query)).scalar_one()
    events = (
        await db.execute(
            query.order_by(
                PerceptionEvent.start_time, PerceptionEvent.kind
            ).offset(skip).limit(limit)
        )
    ).scalars().all()
    return {
        "project_id": str(project.id),
        "total": total,
        "events": [serialize_event(e) for e in events],
    }


@router.get("/projects/{project_id}/perception/summary")
async def perception_summary(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Grounded storyline summary: events + transcript + shots/scenes."""
    project: Project = await get_owned_project(project_id, db, current_user)
    return await build_perception_summary(db, project.id)
