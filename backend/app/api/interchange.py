"""Interchange API (Phase 22): Export & Import CMX 3600 EDL, FCPXML, XMEML, and OTIO."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, get_owned_project
from app.models import Project, User
from app.services.interchange_service import InterchangeService

router = APIRouter()
service = InterchangeService()


class InterchangeImportRequest(BaseModel):
    format: str = Field(..., description="edl or otio")
    content: str = Field(..., min_length=1)
    fps: float = Field(30.0, gt=0.0, le=120.0)


@router.get("/")
def get_interchange_info(current_user: User = Depends(get_current_user)):
    return {
        "status": "ok",
        "module": "interchange",
        "supported_export_formats": ["edl", "fcpxml", "xmeml", "otio"],
        "supported_import_formats": ["edl", "otio"],
    }


@router.get("/timelines/{timeline_id}/export")
async def export_timeline_interchange(
    timeline_id: str,
    format: str = Query("fcpxml", description="edl | fcpxml | xmeml | otio"),
    download: bool = Query(False),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    timeline, project, asset_map = await service.get_owned_timeline_and_assets(
        db, timeline_id, current_user.id
    )
    artifact = service.export_timeline(
        timeline=timeline, project=project, asset_map=asset_map, fmt=format
    )
    if download:
        return Response(
            content=artifact.content,
            media_type=artifact.mime_type,
            headers={"Content-Disposition": f'attachment; filename="{artifact.filename}"'},
        )
    return {
        "format": artifact.format,
        "filename": artifact.filename,
        "mime_type": artifact.mime_type,
        "content": artifact.content,
    }


@router.post("/projects/{project_id}/import")
async def import_timeline_interchange(
    project_id: UUID,
    body: InterchangeImportRequest,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    timeline = await service.import_to_timeline(
        db=db,
        project=project,
        fmt=body.format,
        content=body.content,
        fps=body.fps,
    )
    return {
        "status": "imported",
        "timeline_id": str(timeline.id),
        "version_number": timeline.version_number,
        "total_duration": timeline.total_duration,
    }
