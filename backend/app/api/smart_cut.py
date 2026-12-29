"""
SmartCut API — Phase smart cutting: silence detection, scene detection, cut suggestions.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.media_resolver import resolve_media_path
from app.services.smart_cut_service import get_smart_cut_service

router = APIRouter()


class SmartCutRequest(BaseModel):
    media_id: str = Field(..., description="Media asset UUID")
    noise_db: float = Field(-40.0, ge=-90.0, le=0.0, description="Silence threshold dB (e.g. -40.0)")
    silence_min_duration: float = Field(0.5, ge=0.05, le=60.0, description="Minimum silence duration seconds")
    scene_threshold: float = Field(0.3, ge=0.0, le=1.0, description="Scene change detection threshold 0-1")


@router.post("/analyze")
async def analyze_smart_cuts(
    body: SmartCutRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Analyze media for silence and scene changes, return cut suggestions."""
    file_path = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id
    )
    svc = get_smart_cut_service()
    try:
        analysis = await svc.suggest_cuts(
            file_path=file_path,
            noise_db=body.noise_db,
            silence_min_duration=body.silence_min_duration,
            scene_threshold=body.scene_threshold,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Smart cut analysis failed: {exc}")

    from app.models.media import MediaAsset
    asset = (await db.execute(
        select(MediaAsset).where(MediaAsset.id == uuid.UUID(str(body.media_id)))
    )).scalar_one_or_none()
    if isinstance(analysis, dict):
        analysis = {**analysis,
                    "media_duration": float(asset.duration) if asset and asset.duration else None}
    return analysis


@router.post("/silence")
async def detect_silence(
    body: SmartCutRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Detect only silence regions in a media file."""
    file_path = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id
    )
    svc = get_smart_cut_service()
    try:
        silences = await svc.detect_silence(file_path, body.noise_db, body.silence_min_duration)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"media_id": body.media_id, "silence_regions": silences}


@router.post("/scenes")
async def detect_scenes(
    body: SmartCutRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Detect scene changes in a media file."""
    file_path = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id
    )
    svc = get_smart_cut_service()
    try:
        scenes = await svc.detect_scene_changes(file_path, body.scene_threshold)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"media_id": body.media_id, "scene_changes": scenes}
