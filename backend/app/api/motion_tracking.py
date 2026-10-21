from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.motion_tracking_service import get_motion_tracking_service
import os

router = APIRouter()

class MotionDetectRequest(BaseModel):
    file_path: str
    sensitivity: float = Field(0.1, ge=0.01, le=1.0)

class CropTrackRequest(BaseModel):
    file_path: str
    start_time: float = Field(0.0, ge=0)
    duration: float = Field(5.0, ge=0.1, le=60.0)

class StabilizeRequest(BaseModel):
    shakiness: int = Field(5, ge=1, le=10)
    accuracy: int = Field(15, ge=1, le=15)
    smoothing: int = Field(10, ge=1, le=30)

@router.post('/detect')
async def detect_motion(body: MotionDetectRequest = Body(...), current_user: User = Depends(get_current_user)):
    if not os.path.exists(body.file_path):
        raise HTTPException(status_code=404, detail='File not found')
    svc = get_motion_tracking_service()
    regions = await svc.detect_motion_regions(body.file_path, body.sensitivity)
    return {'file_path': body.file_path, 'motion_regions': regions, 'count': len(regions)}

@router.post('/crop-track')
async def crop_track(body: CropTrackRequest = Body(...), current_user: User = Depends(get_current_user)):
    if not os.path.exists(body.file_path):
        raise HTTPException(status_code=404, detail='File not found')
    svc = get_motion_tracking_service()
    crop = await svc.track_crop_region(body.file_path, body.start_time, body.duration)
    return {'crop': crop}

@router.post('/stabilize-filter')
async def get_stabilize_filter(body: StabilizeRequest = Body(...), current_user: User = Depends(get_current_user)):
    svc = get_motion_tracking_service()
    analysis, transform = svc.build_stabilize_filter(body.shakiness, body.accuracy, body.smoothing)
    return {'analysis_filter': analysis, 'transform_filter': transform, 'note': 'Requires two-pass FFmpeg rendering'}

@router.post('/intensity')
async def motion_intensity(body: dict = Body(...), current_user: User = Depends(get_current_user)):
    file_path = body.get('file_path', '')
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail='File not found')
    svc = get_motion_tracking_service()
    stats = await svc.analyze_motion_intensity(file_path)
    return {'file_path': file_path, **stats}
