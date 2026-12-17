"""
Advanced Audio Mixer API — EQ/fade filter builders (string only, applied=false),
real loudness analysis, real normalize-file render, and measured stats.
"""
from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.audio_mixer_service import get_audio_mixer_service
from app.services.media_resolver import resolve_media_path

router = APIRouter()

class EQRequest(BaseModel):
    file_path: str = ""
    bass: float = Field(0.0, ge=-20, le=20)
    mid: float = Field(0.0, ge=-20, le=20)
    treble: float = Field(0.0, ge=-20, le=20)

class FadeRequest(BaseModel):
    file_path: str = ""
    fade_in: float = Field(0.0, ge=0)
    fade_out: float = Field(0.0, ge=0)
    duration: float = Field(0.0, ge=0)

class NormalizeLoudnessRequest(BaseModel):
    file_path: Optional[str] = None
    media_id: Optional[str] = None
    target_lufs: float = Field(-14.0, ge=-60, le=0)

@router.post('/eq-filter')
async def get_eq_filter(
    body: EQRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_audio_mixer_service()
    filt = svc.build_eq_filter(body.bass, body.mid, body.treble)
    return {'eq_filter': filt, 'applied': False, 'bass': body.bass, 'mid': body.mid, 'treble': body.treble}

@router.post('/fade-filter')
async def get_fade_filter(
    body: FadeRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_audio_mixer_service()
    filt = svc.build_fade_filter(body.fade_in, body.fade_out, body.duration)
    return {'fade_filter': filt, 'applied': False}

@router.post('/normalize')
async def analyze_loudness(
    body: NormalizeLoudnessRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    resolved_path = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.file_path
    )
    svc = get_audio_mixer_service()
    stats = await svc.normalize_loudness(resolved_path, body.target_lufs)
    return {'file_path': resolved_path, 'target_lufs': body.target_lufs, 'applied': False, 'stats': stats}

@router.post('/stats')
async def get_audio_stats(
    body: dict = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    resolved_path = await resolve_media_path(
        db=db,
        current_user=current_user,
        media_id=body.get('media_id'),
        file_path=body.get('file_path'),
    )
    svc = get_audio_mixer_service()
    stats = await svc.get_audio_stats(resolved_path)
    return {'file_path': resolved_path, **stats}


class NormalizeFileRequest(NormalizeLoudnessRequest):
    output_filename: str = "normalized.m4a"

@router.post('/normalize-file')
async def normalize_loudness_file(
    body: NormalizeFileRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Real two-pass loudnorm render into the user's media storage."""
    import os
    import re
    from app.core.config import settings
    resolved_path = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.file_path
    )
    safe = re.sub(r'[^A-Za-z0-9._-]', '_', os.path.basename(body.output_filename)) or 'normalized.m4a'
    out_dir = os.path.join(settings.MEDIA_STORAGE_ROOT, str(current_user.id), 'audio')
    os.makedirs(out_dir, exist_ok=True)
    result = await get_audio_mixer_service().normalize_loudness_file(
        resolved_path, os.path.join(out_dir, safe), body.target_lufs)
    return {'applied': True, 'target_lufs': body.target_lufs, **result}
