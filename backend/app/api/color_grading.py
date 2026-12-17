"""
Color Grading API — Phase 12B
Endpoints:
  GET  /api/v1/color/presets
  POST /api/v1/color/apply-preset
  POST /api/v1/color/suggest (rule-based; /ai-suggest legacy alias)
  POST /api/v1/color/per-clip
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.services import color_grading as cg_service

router = APIRouter()


# ---------------------------------------------------------------------------
# Request/Response schemas
# ---------------------------------------------------------------------------


class ApplyPresetRequest(BaseModel):
    timeline_id: str
    preset: str


class AISuggestRequest(BaseModel):
    """Pass the visual analysis payload from the analyser service."""
    shot_analysis: Dict[str, Any]
    timeline_id: Optional[str] = None  # If provided, auto-applies the suggestion


class PerClipColorRequest(BaseModel):
    timeline_id: str
    clip_id: str
    settings: Dict[str, Any]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/presets", summary="List available LUT colour presets")
async def list_color_presets(
    _current_user: User = Depends(get_current_user),
):
    """Return all built-in LUT presets with preview metadata."""
    presets = cg_service.list_presets()
    return {
        "presets": presets,
        "total": len(presets),
    }


@router.post("/apply-preset", summary="Apply a colour preset to a timeline")
async def apply_color_preset(
    body: ApplyPresetRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(get_current_user),
):
    """Apply a named LUT preset to the given timeline."""
    try:
        result = await cg_service.apply_color_preset(
            timeline_id=body.timeline_id,
            preset_name=body.preset,
            db=db,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return result


@router.post("/suggest", summary="Rule-based colour preset suggestion from shot analysis")
@router.post("/ai-suggest", summary="Rule-based colour preset suggestion (legacy alias)", deprecated=True)
async def ai_suggest_color(
    body: AISuggestRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(get_current_user),
):
    """
    Analyse shot visual data and recommend the best LUT preset.
    If ``timeline_id`` is provided, also applies the suggestion.
    """
    suggested_preset = await cg_service.ai_suggest_color(body.shot_analysis)

    response: Dict[str, Any] = {
        "suggested_preset": suggested_preset,
        "engine": "rule_based_shot_analysis",
        "preset_info": cg_service.BUILTIN_LUTS.get(suggested_preset, {}),
    }

    if body.timeline_id:
        try:
            apply_result = await cg_service.apply_color_preset(
                timeline_id=body.timeline_id,
                preset_name=suggested_preset,
                db=db,
            )
            response["applied"] = True
            response["color_meta"] = apply_result["color_meta"]
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
    else:
        response["applied"] = False

    return response


@router.post("/per-clip", summary="Apply colour settings to an individual clip")
async def apply_per_clip_color(
    body: PerClipColorRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(get_current_user),
):
    """Apply custom colour settings to a specific clip within a timeline."""
    try:
        result = await cg_service.apply_clip_color_settings(
            timeline_id=body.timeline_id,
            clip_id=body.clip_id,
            settings=body.settings,
            db=db,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return result
