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
from app.services.smart_cut_service import get_smart_cut_service

router = APIRouter()


class SmartCutRequest(BaseModel):
    media_id: str = Field(..., description="Media asset UUID")
    noise_db: float = Field(-40.0, description="Silence threshold dB (e.g. -40.0)")
    silence_min_duration: float = Field(0.5, description="Minimum silence duration seconds")
    scene_threshold: float = Field(0.3, description="Scene change detection threshold 0-1")


def _resolve_file_path(asset: Any) -> str:
    file_path = getattr(asset, "file_path", None) or getattr(asset, "storage_path", None)
    if not file_path and getattr(asset, "storage_key", None):
        try:
            from app.services.storage import get_storage_service
            storage = get_storage_service()
            file_path = storage.get_path(asset.storage_key)
        except Exception:
            pass
    if not file_path:
        raise HTTPException(status_code=400, detail="Media asset has no file path")
    return str(file_path)


@router.post("/analyze")
async def analyze_smart_cuts(
    body: SmartCutRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Analyze media for silence and scene changes, return cut suggestions."""
    from app.models.media import MediaAsset
    try:
        media_uuid = UUID(body.media_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid media_id UUID")

    result = await db.execute(select(MediaAsset).where(MediaAsset.id == media_uuid))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail=f"Media {body.media_id} not found")
    
    file_path = _resolve_file_path(asset)
    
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
    
    return analysis


@router.post("/silence")
async def detect_silence(
    body: SmartCutRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Detect only silence regions in a media file."""
    from app.models.media import MediaAsset
    try:
        media_uuid = UUID(body.media_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid media_id UUID")

    result = await db.execute(select(MediaAsset).where(MediaAsset.id == media_uuid))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail=f"Media {body.media_id} not found")
    
    file_path = _resolve_file_path(asset)
    
    svc = get_smart_cut_service()
    silences = await svc.detect_silence(file_path, body.noise_db, body.silence_min_duration)
    return {"media_id": body.media_id, "silence_regions": silences}


@router.post("/scenes")
async def detect_scenes(
    body: SmartCutRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Detect scene changes in a media file."""
    from app.models.media import MediaAsset
    try:
        media_uuid = UUID(body.media_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid media_id UUID")

    result = await db.execute(select(MediaAsset).where(MediaAsset.id == media_uuid))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail=f"Media {body.media_id} not found")
    
    file_path = _resolve_file_path(asset)
    
    svc = get_smart_cut_service()
    scenes = await svc.detect_scene_changes(file_path, body.scene_threshold)
    return {"media_id": body.media_id, "scene_changes": scenes}
