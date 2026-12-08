from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.dependencies import get_current_user
from app.models import User
from app.services.rlhf_learning_loop import ContinuousLearningEngine

router = APIRouter()
rlhf_engine = ContinuousLearningEngine()


class CorrectionRequest(BaseModel):
    original_prompt: str
    ai_output: str
    user_correction: str
    new_correct_output: str


@router.post("/correction")
async def submit_correction(
    request: CorrectionRequest,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Capture user correction feedback in the RLHF JSONL log for prompt injection and offline dataset extraction."""
    success = rlhf_engine.capture_user_correction(
        original_prompt=request.original_prompt,
        ai_output=request.ai_output,
        user_correction=request.user_correction,
        new_correct_output=request.new_correct_output,
    )

    if not success:
        raise HTTPException(status_code=500, detail="Failed to write correction to feedback log.")

    summary = rlhf_engine.summarize_pending_corrections()
    return {
        "status": "recorded",
        "message": "Correction saved to feedback log and included in prompt-correction context.",
        "pending_corrections": summary["pending_corrections"],
    }
