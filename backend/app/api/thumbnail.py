import os
import tempfile
import uuid
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.media_resolver import resolve_media_path
from app.services.thumbnail_service import get_thumbnail_service

router = APIRouter()


def _thumb_temp_dir(*parts: str) -> str:
    return os.path.join(tempfile.gettempdir(), "ai_video_director_thumbnails", *parts)


class ExtractFrameRequest(BaseModel):
    video_path: Optional[str] = None
    media_id: Optional[str] = None
    timestamp: float = Field(0.0, ge=0)
    width: int = Field(1280, ge=160, le=3840)
    height: int = Field(720, ge=90, le=2160)


class BestFramesRequest(BaseModel):
    video_path: Optional[str] = None
    media_id: Optional[str] = None
    count: int = Field(5, ge=1, le=20)


class TextOverlayRequest(BaseModel):
    image_path: str
    title: str
    subtitle: Optional[str] = ""
    font_size: int = Field(72, ge=12, le=200)
    font_color: str = "white"


@router.post("/extract-frame")
async def extract_frame(
    body: ExtractFrameRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    video_path = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.video_path
    )
    svc = get_thumbnail_service()
    out = _thumb_temp_dir(f"{uuid.uuid4()}.jpg")
    try:
        path = await svc.extract_frame(video_path, body.timestamp, out, body.width, body.height)
        return {"path": path, "output_path": path, "timestamp": body.timestamp, "exists": os.path.exists(path)}
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/best-frames")
async def find_best_frames(
    body: BestFramesRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    video_path = await resolve_media_path(
        db=db, current_user=current_user, media_id=body.media_id, file_path=body.video_path
    )
    svc = get_thumbnail_service()
    output_dir = _thumb_temp_dir(str(uuid.uuid4()))
    frames = await svc.find_best_frames(video_path, body.count, output_dir)
    if not frames:
        # Fallback: sample evenly spaced frames when scene delta threshold finds none
        fallback = await svc.extract_frame(video_path, 0.5, os.path.join(output_dir, "thumb_001.jpg"))
        if os.path.exists(fallback):
            frames = [{"index": 1, "path": fallback, "timestamp": 0.5, "exists": True}]
    return {"frames": frames, "count": len(frames)}


@router.post("/add-text-overlay")
async def add_text_overlay(
    body: TextOverlayRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    if not os.path.exists(body.image_path):
        raise HTTPException(status_code=404, detail="Image not found")
    svc = get_thumbnail_service()
    out = _thumb_temp_dir(f"{uuid.uuid4()}_overlay.jpg")
    try:
        path = await svc.add_text_overlay(
            body.image_path, out, body.title, body.subtitle or "", body.font_size, body.font_color
        )
        return {"output_path": path, "exists": os.path.exists(path)}
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
