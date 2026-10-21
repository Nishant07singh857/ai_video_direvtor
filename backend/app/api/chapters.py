from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import List, Dict, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
try:
    from app.core.dependencies import get_current_user
except ImportError:
    from app.core.security import get_current_user
from app.models.user import User
from app.services.chapters_service import get_chapters_service

router = APIRouter()

class TranscriptSegment(BaseModel):
    start_time: float
    end_time: float
    text: str

class ChaptersFromTranscriptRequest(BaseModel):
    segments: List[TranscriptSegment]
    min_chapter_duration: float = Field(30.0, ge=5.0)
    max_chapters: int = Field(20, ge=2, le=50)

class ChaptersFromScenesRequest(BaseModel):
    scene_changes: List[Dict[str, Any]]
    min_chapter_duration: float = Field(30.0, ge=5.0)

class FormatDescriptionRequest(BaseModel):
    chapters: List[Dict[str, Any]]
    prefix: Optional[str] = ''

@router.post('/from-transcript')
async def generate_chapters_from_transcript(
    body: ChaptersFromTranscriptRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_chapters_service()
    segs = [s.model_dump() for s in body.segments]
    chapters = svc.generate_chapters_from_transcript(
        segs, body.min_chapter_duration, body.max_chapters
    )
    return {'chapters': chapters, 'count': len(chapters)}

@router.post('/from-scenes')
async def generate_chapters_from_scenes(
    body: ChaptersFromScenesRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_chapters_service()
    chapters = svc.generate_chapters_from_scene_changes(
        body.scene_changes, body.min_chapter_duration
    )
    return {'chapters': chapters, 'count': len(chapters)}

@router.post('/format-description')
async def format_youtube_description(
    body: FormatDescriptionRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_chapters_service()
    desc = svc.format_youtube_description(body.chapters, body.prefix or '')
    return {'description': desc, 'chapters_count': len(body.chapters)}
