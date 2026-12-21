from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.chapters_service import get_chapters_service
from app.services.media_resolver import resolve_media_path

router = APIRouter()


class TranscriptSegment(BaseModel):
    start_time: float = Field(..., ge=0)
    end_time: float = Field(..., ge=0)
    text: str


class ChaptersFromTranscriptRequest(BaseModel):
    segments: List[TranscriptSegment]
    min_chapter_duration: float = Field(30.0, ge=5.0)
    max_chapters: int = Field(20, ge=2, le=50)


class ChaptersFromScenesRequest(BaseModel):
    scene_changes: Optional[List[Dict[str, Any]]] = None
    media_id: Optional[str] = None
    file_path: Optional[str] = None
    min_chapter_duration: float = Field(30.0, ge=5.0)


class FormatDescriptionRequest(BaseModel):
    chapters: List[Dict[str, Any]]
    prefix: Optional[str] = ""


@router.post("/from-transcript")
async def generate_chapters_from_transcript(
    body: ChaptersFromTranscriptRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_chapters_service()
    segs = [s.model_dump() for s in body.segments]
    chapters = svc.generate_chapters_from_transcript(
        segs, body.min_chapter_duration, body.max_chapters
    )
    return {"chapters": chapters, "count": len(chapters)}


@router.post("/from-scenes")
async def generate_chapters_from_scenes(
    body: ChaptersFromScenesRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scene_changes = body.scene_changes
    if scene_changes is None and (body.media_id or body.file_path):
        from app.services.smart_cut_service import get_smart_cut_service

        resolved = await resolve_media_path(
            db=db, current_user=current_user, media_id=body.media_id, file_path=body.file_path
        )
        scene_changes = await get_smart_cut_service().detect_scene_changes(resolved)

    svc = get_chapters_service()
    chapters = svc.generate_chapters_from_scene_changes(
        scene_changes or [], body.min_chapter_duration
    )
    return {"chapters": chapters, "count": len(chapters)}


@router.post("/format-description")
async def format_youtube_description(
    body: FormatDescriptionRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_chapters_service()
    try:
        desc = svc.format_youtube_description(body.chapters, body.prefix or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"description": desc, "chapters_count": len(body.chapters)}
