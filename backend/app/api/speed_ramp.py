from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import Optional
try:
    from app.core.dependencies import get_current_user
except ImportError:
    from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.speed_ramp_service import get_speed_ramp_service

router = APIRouter()

class SpeedFilterRequest(BaseModel):
    speed: float = Field(1.0, ge=0.1, le=10.0, description='Speed multiplier: 0.5=half, 2.0=2x')

class SpeedClipRequest(BaseModel):
    input_path: str
    output_path: str
    speed: float = Field(1.0, ge=0.1, le=10.0)

class FreezeFrameRequest(BaseModel):
    freeze_start: float = Field(..., ge=0)
    freeze_duration: float = Field(1.0, ge=0.1, le=30.0)

@router.post('/filter')
async def get_speed_filter(
    body: SpeedFilterRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_speed_ramp_service()
    vf, af = svc.build_speed_filter(body.speed)
    return {'speed': body.speed, 'video_filter': vf, 'audio_filter': af}

@router.post('/apply')
async def apply_speed(
    body: SpeedClipRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    import os
    if not os.path.exists(body.input_path):
        raise HTTPException(status_code=404, detail='Input file not found')
    svc = get_speed_ramp_service()
    try:
        out = await svc.apply_speed_to_clip(body.input_path, body.output_path, body.speed)
        return {'output_path': out, 'speed': body.speed, 'status': 'done'}
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post('/freeze-filter')
async def get_freeze_filter(
    body: FreezeFrameRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_speed_ramp_service()
    filt = svc.build_freeze_filter(body.freeze_start, body.freeze_duration)
    return {'freeze_filter': filt, 'freeze_start': body.freeze_start, 'freeze_duration': body.freeze_duration}
