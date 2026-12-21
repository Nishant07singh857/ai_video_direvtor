from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import List, Optional
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.script_to_video_service import get_script_to_video_service

router = APIRouter()

class ScriptParseRequest(BaseModel):
    script_text: str = Field(..., min_length=10, max_length=50000)
    fps: float = Field(30.0, ge=23.976, le=60.0)

@router.post('/parse')
async def parse_script(body: ScriptParseRequest = Body(...), current_user: User = Depends(get_current_user)):
    svc = get_script_to_video_service()
    segments = svc.parse_script(body.script_text)
    if not segments:
        raise HTTPException(status_code=400, detail='Could not parse any segments from script')
    timeline = svc.generate_timeline_json(segments, body.fps)
    return {'segments': segments, 'timeline': timeline}

@router.post('/suggest-broll')
async def suggest_broll(body: ScriptParseRequest = Body(...), current_user: User = Depends(get_current_user)):
    svc = get_script_to_video_service()
    segments = svc.parse_script(body.script_text)
    if not segments:
        raise HTTPException(status_code=400, detail='Could not parse any segments from script')
    suggestions = svc.suggest_broll_for_segments(segments)
    return {'suggestions': suggestions}
