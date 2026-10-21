from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import Optional
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.voice_dubbing_service import get_voice_dubbing_service
import os

router = APIRouter()

class ReplaceAudioRequest(BaseModel):
    video_path: str
    audio_path: str
    output_path: Optional[str] = None
    keep_original_volume: float = Field(0.0, ge=0.0, le=1.0)
    new_audio_volume: float = Field(1.0, ge=0.0, le=5.0)

class ExtractAudioRequest(BaseModel):
    video_path: str
    output_path: Optional[str] = None

class MuteRequest(BaseModel):
    video_path: str
    output_path: Optional[str] = None

@router.post('/replace')
async def replace_audio(body: ReplaceAudioRequest = Body(...), current_user: User = Depends(get_current_user)):
    for p in [body.video_path, body.audio_path]:
        if not os.path.exists(p):
            raise HTTPException(status_code=404, detail=f'File not found: {p}')
    svc = get_voice_dubbing_service()
    try:
        out = await svc.replace_audio(body.video_path, body.audio_path, body.output_path, body.keep_original_volume, body.new_audio_volume)
        return {'output_path': out, 'status': 'done'}
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post('/extract')
async def extract_audio(body: ExtractAudioRequest = Body(...), current_user: User = Depends(get_current_user)):
    if not os.path.exists(body.video_path):
        raise HTTPException(status_code=404, detail='Video not found')
    svc = get_voice_dubbing_service()
    try:
        out = await svc.extract_audio(body.video_path, body.output_path)
        return {'output_path': out, 'status': 'done'}
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post('/mute')
async def mute_video(body: MuteRequest = Body(...), current_user: User = Depends(get_current_user)):
    if not os.path.exists(body.video_path):
        raise HTTPException(status_code=404, detail='Video not found')
    svc = get_voice_dubbing_service()
    try:
        out = await svc.mute_video(body.video_path, body.output_path)
        return {'output_path': out, 'status': 'done'}
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
