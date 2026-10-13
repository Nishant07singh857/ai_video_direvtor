"""
Compositing API — Phase 13
Endpoints:
  POST /api/v1/compositing/blend-mode
  POST /api/v1/compositing/picture-in-picture
  GET  /api/v1/compositing/{clip_id}
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Union
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.services.compositing_service import (
    CompositingService,
    apply_blend_mode,
    apply_picture_in_picture,
    get_clip_compositing,
    set_clip_opacity,
)

router = APIRouter()
service = CompositingService()


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class BlendModeRequest(BaseModel):
    clip_id: str
    blend_mode: str = Field("normal", description="Blend mode (normal, multiply, screen, overlay, darken, lighten, soft_light, hard_light)")
    opacity: Optional[float] = Field(1.0, ge=0.0, le=100.0, description="Opacity (0.0 to 1.0 or 0 to 100)")


class PictureInPictureRequest(BaseModel):
    timeline_id: str
    main_clip_id: str
    overlay_clip_id: str
    position: Any = Field("top-right", description="Position preset (top-right, bottom-right, etc.) or {x, y}")
    size: Any = Field(0.3, description="Size preset (small, medium, large) or scale multiplier")


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/", summary="Compositing service info")
def get_compositing_info():
    """Return compositing subsystem status."""
    return service.get_info()


@router.post("/blend-mode", summary="Apply blend mode and opacity to a clip")
async def update_clip_blend_mode(
    body: BlendModeRequest = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """
    Apply a blend mode and opacity to a clip on the timeline,
    persisting into the ClipCompositing model and timeline clip state.
    """
    try:
        comp = await apply_blend_mode(
            clip_id=body.clip_id,
            blend_mode=body.blend_mode,
            opacity=body.opacity,
            db=db,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to apply blend mode: {str(exc)}",
        ) from exc

    mode_val = comp.blend_mode.value if hasattr(comp.blend_mode, "value") else str(comp.blend_mode)
    return {
        "status": "success",
        "clip_id": body.clip_id,
        "blend_mode": mode_val,
        "opacity": comp.opacity,
        "compositing": {
            "id": str(comp.id),
            "timeline_id": str(comp.timeline_id),
            "track_item_id": comp.track_item_id,
            "position_x": comp.position_x,
            "position_y": comp.position_y,
            "scale_x": comp.scale_x,
            "scale_y": comp.scale_y,
            "rotation": comp.rotation,
            "opacity": comp.opacity,
            "blend_mode": mode_val,
        },
    }


@router.post("/picture-in-picture", summary="Apply picture-in-picture relationship")
async def create_picture_in_picture(
    body: PictureInPictureRequest = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """
    Apply Picture-in-Picture relationship between an overlay clip and a main clip,
    saving transform values on the overlay clip and tracking the relationship on the timeline.
    """
    try:
        result = await apply_picture_in_picture(
            timeline_id=body.timeline_id,
            main_clip_id=body.main_clip_id,
            overlay_clip_id=body.overlay_clip_id,
            position=body.position,
            size=body.size,
            db=db,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to apply picture-in-picture: {str(exc)}",
        ) from exc

    return result


@router.get("/{clip_id}", summary="Get compositing settings for a clip")
async def get_clip_compositing_endpoint(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Retrieve compositing and transform parameters for a specified clip."""
    try:
        comp_data = await get_clip_compositing(clip_id=clip_id, db=db)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve compositing settings: {str(exc)}",
        ) from exc
    return comp_data
