from fastapi import APIRouter, Depends, HTTPException, Body
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from typing import Optional, List
try:
    from app.core.dependencies import get_current_user
except ImportError:
    from app.core.security import get_current_user
from app.models.user import User
from app.services.thumbnail_service import get_thumbnail_service
import os, uuid

router = APIRouter()

class ExtractFrameRequest(BaseModel):
    video_path: str
    timestamp: float = Field(0.0, ge=0)
    width: int = Field(1280, ge=100)
    height: int = Field(720, ge=100)

class BestFramesRequest(BaseModel):
    video_path: str
    count: int = Field(5, ge=1, le=20)

class TextOverlayRequest(BaseModel):
    image_path: str
    title: str
    subtitle: Optional[str] = ''
    font_size: int = Field(72, ge=12, le=200)
    font_color: str = 'white'

@router.post('/extract-frame')
async def extract_frame(
    body: ExtractFrameRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    if not os.path.exists(body.video_path):
        raise HTTPException(status_code=404, detail='Video not found')
    svc = get_thumbnail_service()
    out = f'/tmp/thumbnails/{uuid.uuid4()}.jpg'
    try:
        path = await svc.extract_frame(body.video_path, body.timestamp, out, body.width, body.height)
        return {'path': path, 'timestamp': body.timestamp, 'exists': os.path.exists(path)}
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post('/best-frames')
async def find_best_frames(
    body: BestFramesRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    if not os.path.exists(body.video_path):
        raise HTTPException(status_code=404, detail='Video not found')
    svc = get_thumbnail_service()
    output_dir = f'/tmp/thumbnails/{uuid.uuid4()}'
    frames = await svc.find_best_frames(body.video_path, body.count, output_dir)
    return {'frames': frames, 'count': len(frames)}

@router.post('/add-text-overlay')
async def add_text_overlay(
    body: TextOverlayRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    if not os.path.exists(body.image_path):
        raise HTTPException(status_code=404, detail='Image not found')
    svc = get_thumbnail_service()
    out = f'/tmp/thumbnails/{uuid.uuid4()}_overlay.jpg'
    try:
        path = await svc.add_text_overlay(body.image_path, out, body.title, body.subtitle or '', body.font_size, body.font_color)
        return {'output_path': path, 'exists': os.path.exists(path)}
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
