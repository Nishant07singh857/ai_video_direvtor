from __future__ import annotations

import re
from typing import List, Optional

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, Field

from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.broll_suggester import KEYWORD_TOPICS, get_broll_suggester

router = APIRouter()


class TranscriptSeg(BaseModel):
    start_time: float
    end_time: float
    text: str


class BRollRequest(BaseModel):
    segments: Optional[List[TranscriptSeg]] = None
    script_text: Optional[str] = None
    max_suggestions: int = Field(10, ge=1, le=50)


class SearchQueryRequest(BaseModel):
    topics: Optional[List[str]] = None
    script_text: Optional[str] = None
    style: str = "cinematic"


def _segments_from_script(script_text: str) -> List[dict]:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", script_text) if s.strip()]
    cursor = 0.0
    segs = []
    for sent in sentences:
        dur = max(2.0, min(8.0, len(sent.split()) * 0.45))
        segs.append({"start_time": round(cursor, 2), "end_time": round(cursor + dur, 2), "text": sent})
        cursor += dur
    return segs


@router.post("/suggest")
async def suggest_broll(
    body: BRollRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_broll_suggester()
    if body.segments:
        segs = [s.model_dump() for s in body.segments]
    elif body.script_text:
        segs = _segments_from_script(body.script_text)
    else:
        segs = []
    suggestions = svc.suggest_broll_for_transcript(segs, body.max_suggestions)
    labels = [
        f"{s['topic']}: {', '.join(s.get('search_terms', []))}"
        for s in suggestions
    ]
    return {
        "suggestions": suggestions,
        "labels": labels,
        "count": len(suggestions),
    }


@router.post("/search-queries")
async def generate_search_queries(
    body: SearchQueryRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_broll_suggester()
    topics = list(body.topics or [])
    if not topics and body.script_text:
        words = re.findall(r"\b\w+\b", body.script_text.lower())
        for word in words:
            topic = KEYWORD_TOPICS.get(word)
            if topic and topic not in topics:
                topics.append(topic)
        if not topics:
            topics = [w for w in words if len(w) > 3][:4]
    queries = svc.suggest_search_queries(topics, body.style)
    return {"queries": queries, "count": len(queries)}
