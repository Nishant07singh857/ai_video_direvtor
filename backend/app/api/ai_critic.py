from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Dict, Any, List, Optional
from app.services.ai_critic import get_ai_critic_service, CriticReport

router = APIRouter()
critic_service = get_ai_critic_service()

class TimelineRequest(BaseModel):
    timeline: Dict[str, Any]

class ReviseRequest(BaseModel):
    timeline: Dict[str, Any]
    report: Optional[CriticReport] = None

@router.post("/analyze", response_model=CriticReport)
async def analyze_timeline(request: TimelineRequest):
    try:
        report = await critic_service.analyze(request.timeline)
        return report
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/revise")
async def revise_timeline(request: ReviseRequest):
    try:
        revised = await critic_service.self_revise(request.timeline, request.report)
        return {"revised_timeline": revised}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

