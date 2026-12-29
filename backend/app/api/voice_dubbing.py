from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.media_resolver import resolve_media_path
from app.services.voice_dubbing_service import get_voice_dubbing_service

router = APIRouter()


class ReplaceAudioRequest(BaseModel):
    video_path: Optional[str] = None
    media_id: Optional[str] = None
    audio_path: Optional[str] = None
    audio_media_id: Optional[str] = None
    output_path: Optional[str] = None
    keep_original_volume: float = Field(0.0, ge=0.0, le=1.0)
    new_audio_volume: float = Field(1.0, ge=0.0, le=5.0)


class ExtractAudioRequest(BaseModel):
    video_path: Optional[str] = None
    media_id: Optional[str] = None
    output_path: Optional[str] = None


class MuteRequest(BaseModel):
    video_path: Optional[str] = None
    media_id: Optional[str] = None
    output_path: Optional[str] = None


@router.post("/replace")
async def replace_audio(
    body: ReplaceAudioRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    vpath = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.video_path
    )
    apath = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.audio_media_id, file_path=body.audio_path
    )
    svc = get_voice_dubbing_service()
    try:
        out = await svc.replace_audio(
            vpath, apath, body.output_path, body.keep_original_volume, body.new_audio_volume
        )
        from app.services.utility_download import with_download_url
        return with_download_url({"output_path": out, "status": "done"})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/extract")
async def extract_audio(
    body: ExtractAudioRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    vpath = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.video_path
    )
    svc = get_voice_dubbing_service()
    try:
        out = await svc.extract_audio(vpath, body.output_path)
        from app.services.utility_download import with_download_url
        return with_download_url({"output_path": out, "status": "done"})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/mute")
async def mute_video(
    body: MuteRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    vpath = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.video_path
    )
    svc = get_voice_dubbing_service()
    try:
        out = await svc.mute_video(vpath, body.output_path)
        from app.services.utility_download import with_download_url
        return with_download_url({"output_path": out, "status": "done"})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
