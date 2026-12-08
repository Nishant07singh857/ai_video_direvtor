"""Image Editing API (Phase 15): Pillow image adjustments and Ken Burns keyframes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.services.image_editing_service import ImageEditingService

router = APIRouter()
service = ImageEditingService()


class NormalizedCrop(BaseModel):
    x: float = Field(0.0, ge=0.0, le=1.0)
    y: float = Field(0.0, ge=0.0, le=1.0)
    w: float = Field(1.0, gt=0.0, le=1.0)
    h: float = Field(1.0, gt=0.0, le=1.0)


class ResizeDimensions(BaseModel):
    width: int = Field(..., ge=16, le=4096)
    height: int = Field(..., ge=16, le=4096)


class ImageAdjustRequest(BaseModel):
    media_id: Optional[str] = None
    file_path: Optional[str] = None
    brightness: float = Field(1.0, ge=0.1, le=3.0)
    contrast: float = Field(1.0, ge=0.1, le=3.0)
    saturation: float = Field(1.0, ge=0.0, le=3.0)
    sharpness: float = Field(1.0, ge=0.0, le=3.0)
    blur: float = Field(0.0, ge=0.0, le=25.0)
    rotate: float = Field(0.0, ge=-360.0, le=360.0)
    flip_horizontal: bool = False
    flip_vertical: bool = False
    crop: Optional[NormalizedCrop] = None
    resize: Optional[ResizeDimensions] = None
    preset: Optional[str] = None
    output_format: str = "PNG"


class KenBurnsRequest(BaseModel):
    timeline_id: str
    media_asset_id: str
    track_item_id: str = "image-1"
    start_time: float = Field(0.0, ge=0.0)
    duration: float = Field(5.0, gt=0.0)
    start_zoom: float = Field(100.0, ge=25.0, le=400.0)
    end_zoom: float = Field(120.0, ge=25.0, le=400.0)
    pan_direction: str = "none"


@router.get("/")
def get_image_editing_info(current_user: User = Depends(get_current_user)):
    return service.get_info()


@router.post("/adjust")
async def adjust_image(
    body: ImageAdjustRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.process_image(
        db=db,
        current_user=current_user,
        media_id=body.media_id,
        file_path=body.file_path,
        brightness=body.brightness,
        contrast=body.contrast,
        saturation=body.saturation,
        sharpness=body.sharpness,
        blur=body.blur,
        rotate=body.rotate,
        flip_horizontal=body.flip_horizontal,
        flip_vertical=body.flip_vertical,
        crop=body.crop.model_dump() if body.crop else None,
        resize=body.resize.model_dump() if body.resize else None,
        preset=body.preset,
        output_format=body.output_format,
    )


@router.post("/ken-burns")
async def upsert_ken_burns(
    body: KenBurnsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.upsert_ken_burns(
        db=db,
        current_user=current_user,
        timeline_id=body.timeline_id,
        media_asset_id=body.media_asset_id,
        track_item_id=body.track_item_id,
        start_time=body.start_time,
        duration=body.duration,
        start_zoom=body.start_zoom,
        end_zoom=body.end_zoom,
        pan_direction=body.pan_direction,
    )


@router.get("/timelines/{timeline_id}/ken-burns")
async def list_timeline_ken_burns(
    timeline_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return {
        "timeline_id": timeline_id,
        "entries": await service.list_ken_burns(db, current_user, timeline_id),
    }


@router.delete("/ken-burns/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_ken_burns(
    entry_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await service.delete_ken_burns(db, current_user, entry_id)
