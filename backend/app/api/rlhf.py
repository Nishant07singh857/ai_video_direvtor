from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.dependencies import get_current_user
from app.models import User
from app.services.rlhf_learning_loop import CorrectionLogEngine

router = APIRouter()
# Legacy route prefix /api/v1/rlhf (set in main.py) is kept for backward
# compatibility. This is a correction log, not RLHF: no reward model,
# preference optimisation, or automatic retraining happens here.
correction_log = CorrectionLogEngine()
rlhf_engine = correction_log  # legacy alias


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
    """Record a user correction in the correction log (legacy /rlhf route).

    Entries feed prompt-correction context and offline review only; they do
    not retrain any model.
    """
    success = correction_log.capture_user_correction(
        original_prompt=request.original_prompt,
        ai_output=request.ai_output,
        user_correction=request.user_correction,
        new_correct_output=request.new_correct_output,
    )

    if not success:
        raise HTTPException(status_code=500, detail="Failed to write correction to feedback log.")

    summary = correction_log.summarize_pending_corrections()
    return {
        "status": "recorded",
        "system": "correction_log",
        "message": "Correction saved to correction log and included in prompt-correction context. No model is updated automatically.",
        "pending_corrections": summary["pending_corrections"],
    }


@router.get("/status")
async def correction_log_status(
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Honest status: correction log, not an RLHF/preference-learning loop."""
    summary = correction_log.summarize_pending_corrections()
    return {
        "system": "correction_log",
        "legacy_route_prefix": "/api/v1/rlhf",
        "is_rlhf": False,
        "automatic_retraining": False,
        "pending_corrections": summary["pending_corrections"],
    }
