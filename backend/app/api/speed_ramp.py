import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.media_resolver import resolve_media_path
from app.services.speed_ramp_service import get_speed_ramp_service

router = APIRouter()


class SpeedFilterRequest(BaseModel):
    speed: float = Field(1.0, ge=0.1, le=10.0, description="Speed multiplier: 0.5=half, 2.0=2x")


class SpeedClipRequest(BaseModel):
    input_path: Optional[str] = None
    media_id: Optional[str] = None
    # Accepted for backward compatibility but IGNORED: honoring a
    # client-supplied output path is an arbitrary-file-write primitive
    # (ffmpeg -y overwrites). Output is always server-generated under
    # MEDIA_STORAGE_ROOT and returned in the response.
    output_path: Optional[str] = None
    speed: float = Field(1.0, ge=0.1, le=10.0)


class FreezeFrameRequest(BaseModel):
    freeze_start: float = Field(..., ge=0)
    freeze_duration: float = Field(1.0, ge=0.1, le=30.0)


@router.post("/filter")
async def get_speed_filter(
    body: SpeedFilterRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_speed_ramp_service()
    vf, af = svc.build_speed_filter(body.speed)
    return {"speed": body.speed, "video_filter": vf, "audio_filter": af}


@router.post("/apply")
async def apply_speed(
    body: SpeedClipRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    resolved_input = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.input_path
    )
    out_dir = Path(settings.MEDIA_STORAGE_ROOT) / "speed_ramp"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = str(out_dir / f"speed_{body.speed}x_{uuid.uuid4().hex}.mp4")
    svc = get_speed_ramp_service()
    try:
        out = await svc.apply_speed_to_clip(resolved_input, out_path, body.speed)
        from app.services.utility_download import with_download_url
        return with_download_url({"output_path": out, "speed": body.speed, "status": "done"})
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/freeze-filter")
async def get_freeze_filter(
    body: FreezeFrameRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_speed_ramp_service()
    filt = svc.build_freeze_filter(body.freeze_start, body.freeze_duration)
    return {
        "freeze_filter": filt,
        "freeze_start": body.freeze_start,
        "freeze_duration": body.freeze_duration,
    }
