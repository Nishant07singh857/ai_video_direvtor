from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.media_resolver import resolve_media_path
from app.services.motion_tracking_service import get_motion_tracking_service

router = APIRouter()


class MotionDetectRequest(BaseModel):
    file_path: Optional[str] = None
    media_id: Optional[str] = None
    sensitivity: float = Field(0.1, ge=0.01, le=1.0)


class CropTrackRequest(BaseModel):
    file_path: Optional[str] = None
    media_id: Optional[str] = None
    start_time: float = Field(0.0, ge=0)
    duration: float = Field(5.0, ge=0.1, le=60.0)


class StabilizeRequest(BaseModel):
    shakiness: int = Field(5, ge=1, le=10)
    accuracy: int = Field(15, ge=1, le=15)
    smoothing: int = Field(10, ge=1, le=30)


@router.post("/detect")
async def detect_motion(
    body: MotionDetectRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    resolved = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.file_path
    )
    svc = get_motion_tracking_service()
    try:
        regions = await svc.detect_motion_regions(resolved, body.sensitivity)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"file_path": resolved, "motion_regions": regions, "count": len(regions)}


@router.post("/crop-track")
async def crop_track(
    body: CropTrackRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    resolved = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.file_path
    )
    svc = get_motion_tracking_service()
    try:
        crop = await svc.track_crop_region(resolved, body.start_time, body.duration)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"crop": crop}


@router.post("/stabilize-filter")
async def get_stabilize_filter(
    body: StabilizeRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_motion_tracking_service()
    analysis, transform = svc.build_stabilize_filter(body.shakiness, body.accuracy, body.smoothing)
    return {
        "analysis_filter": analysis,
        "transform_filter": transform,
        "note": "Requires two-pass FFmpeg rendering",
    }


@router.post("/intensity")
async def motion_intensity(
    body: dict = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    resolved = await resolve_media_path(
        db=db,
        current_user=current_user,
        media_id=body.get("media_id"),
        file_path=body.get("file_path"),
    )
    svc = get_motion_tracking_service()
    try:
        stats = await svc.analyze_motion_intensity(resolved)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"file_path": resolved, **stats}
