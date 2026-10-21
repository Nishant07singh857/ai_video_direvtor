from __future__ import annotations
from typing import List, Dict, Any, Optional
from fastapi import APIRouter, Depends, Body
from pydantic import BaseModel, Field
try:
    from app.core.security import get_current_user
except ImportError:
    from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.broll_suggester import get_broll_suggester

router = APIRouter()


class TranscriptSeg(BaseModel):
    start_time: float
    end_time: float
    text: str


class BRollRequest(BaseModel):
    segments: List[TranscriptSeg]
    max_suggestions: int = Field(10, ge=1, le=50)


class SearchQueryRequest(BaseModel):
    topics: List[str]
    style: str = 'cinematic'


@router.post('/suggest')
async def suggest_broll(
    body: BRollRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_broll_suggester()
    segs = [s.model_dump() for s in body.segments]
    suggestions = svc.suggest_broll_for_transcript(segs, body.max_suggestions)
    return {'suggestions': suggestions, 'count': len(suggestions)}


@router.post('/search-queries')
async def generate_search_queries(
    body: SearchQueryRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_broll_suggester()
    queries = svc.suggest_search_queries(body.topics, body.style)
    return {'queries': queries, 'count': len(queries)}
