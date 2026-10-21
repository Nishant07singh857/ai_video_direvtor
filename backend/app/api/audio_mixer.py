"""
Advanced Audio Mixer API — EQ, normalization, fade, stats.
"""
from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
try:
    from app.core.dependencies import get_current_user
except ImportError:
    from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.audio_mixer_service import get_audio_mixer_service

router = APIRouter()

class EQRequest(BaseModel):
    file_path: str
    bass: float = Field(0.0, ge=-20, le=20)
    mid: float = Field(0.0, ge=-20, le=20)
    treble: float = Field(0.0, ge=-20, le=20)

class FadeRequest(BaseModel):
    file_path: str
    fade_in: float = Field(0.0, ge=0)
    fade_out: float = Field(0.0, ge=0)
    duration: float = Field(0.0, ge=0)

class NormalizeLoudnessRequest(BaseModel):
    file_path: str
    target_lufs: float = Field(-14.0, ge=-60, le=0)

@router.post('/eq-filter')
async def get_eq_filter(
    body: EQRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_audio_mixer_service()
    filt = svc.build_eq_filter(body.bass, body.mid, body.treble)
    return {'eq_filter': filt, 'bass': body.bass, 'mid': body.mid, 'treble': body.treble}

@router.post('/fade-filter')
async def get_fade_filter(
    body: FadeRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_audio_mixer_service()
    filt = svc.build_fade_filter(body.fade_in, body.fade_out, body.duration)
    return {'fade_filter': filt}

@router.post('/normalize')
async def analyze_loudness(
    body: NormalizeLoudnessRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    import os
    if not os.path.exists(body.file_path):
        raise HTTPException(status_code=404, detail='File not found')
    svc = get_audio_mixer_service()
    stats = await svc.normalize_loudness(body.file_path, body.target_lufs)
    return {'file_path': body.file_path, 'target_lufs': body.target_lufs, 'stats': stats}

@router.post('/stats')
async def get_audio_stats(
    body: dict = Body(...),
    current_user: User = Depends(get_current_user),
):
    import os
    file_path = body.get('file_path', '')
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail='File not found')
    svc = get_audio_mixer_service()
    stats = await svc.get_audio_stats(file_path)
    return {'file_path': file_path, **stats}
