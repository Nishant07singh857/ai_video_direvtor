"""AI Critic & Evaluation Suite API (Phase 7 & 42)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.dependencies import get_current_user
from app.models import User
from app.services.ai_critic import CriticReport, get_ai_critic_service
from app.services.evaluation import get_ai_evaluator

router = APIRouter()
critic_service = get_ai_critic_service()


class TimelineRequest(BaseModel):
    timeline: Dict[str, Any]


class ReviseRequest(BaseModel):
    timeline: Dict[str, Any]
    report: Optional[CriticReport] = None


class EvalSuiteRequest(BaseModel):
    scenarios: Optional[List[Dict[str, Any]]] = None


@router.post("/analyze", response_model=CriticReport)
async def analyze_timeline(
    request: TimelineRequest,
    current_user: User = Depends(get_current_user),
):
    try:
        return await critic_service.analyze(request.timeline, user_id=str(current_user.id))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/revise")
async def revise_timeline(
    request: ReviseRequest,
    current_user: User = Depends(get_current_user),
):
    try:
        revised = await critic_service.self_revise(
            request.timeline, request.report, user_id=str(current_user.id)
        )
        return {"revised_timeline": revised}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/evaluate-suite")
async def run_evaluation_suite(
    body: Optional[EvalSuiteRequest] = None,
    current_user: User = Depends(get_current_user),
):
    """Run AI timeline structural & quality regression benchmark suite."""
    evaluator = get_ai_evaluator()
    return evaluator.run_regression_suite(body.scenarios if body else None)
