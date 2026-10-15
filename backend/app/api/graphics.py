"""
Graphics API — Phase 14
Motion Graphics and text overlay management.
Endpoints:
  POST   /api/v1/graphics/add-text
  POST   /api/v1/graphics/add-lower-third
  GET    /api/v1/graphics/{timeline_id}
  PUT    /api/v1/graphics/{layer_id}
  DELETE /api/v1/graphics/{layer_id}
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.database import get_db
from app.models.graphics import GraphicsLayer, GraphicsLayerType
from app.models.phase4 import Timeline

router = APIRouter()


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------

class AddTextRequest(BaseModel):
    timeline_id: str
    text: str = Field(..., description="Text content for overlay")
    start_time: float = Field(0.0, ge=0.0, description="Start time in seconds")
    duration: float = Field(5.0, gt=0.0, description="Duration in seconds")
    font_size: int = Field(48, ge=8, le=200, description="Font size in pixels")
    font_color: str = Field("#FFFFFF", description="Hex color code, e.g. #FFFFFF")
    position_x: float = Field(0.5, ge=0.0, le=1.0, description="Normalized X position (0.0 to 1.0)")
    position_y: float = Field(0.5, ge=0.0, le=1.0, description="Normalized Y position (0.0 to 1.0)")
    font_family: str = Field("Arial", description="Font family name")
    background_color: Optional[str] = Field(None, description="Optional background box color")
    opacity: float = Field(1.0, ge=0.0, le=1.0, description="Layer opacity")


class AddLowerThirdRequest(BaseModel):
    timeline_id: str
    name: str = Field(..., description="Speaker or subject name")
    title: str = Field(..., description="Speaker job title or subtitle")
    start_time: float = Field(0.0, ge=0.0, description="Start time in seconds")
    duration: float = Field(5.0, gt=0.0, description="Duration in seconds")
    font_family: str = Field("Arial", description="Font family name")
    position_x: float = Field(0.2, ge=0.0, le=1.0, description="Normalized X position")
    position_y: float = Field(0.82, ge=0.0, le=1.0, description="Normalized baseline Y position")


class UpdateLayerRequest(BaseModel):
    text: Optional[str] = None
    content: Optional[str] = None
    start_time: Optional[float] = Field(None, ge=0.0)
    duration: Optional[float] = Field(None, gt=0.0)
    font_size: Optional[int] = Field(None, ge=8, le=200)
    font_color: Optional[str] = None
    position_x: Optional[float] = Field(None, ge=0.0, le=1.0)
    position_y: Optional[float] = Field(None, ge=0.0, le=1.0)
    font_family: Optional[str] = None
    background_color: Optional[str] = None
    opacity: Optional[float] = Field(None, ge=0.0, le=1.0)


class GraphicsKeyframeRequest(BaseModel):
    time_seconds: Optional[float] = Field(None, description="Keyframe time in seconds from clip/layer start")
    time_offset: Optional[float] = Field(None, description="Alias for time_seconds")
    property_name: Optional[str] = Field(None, description="Property being animated: x, y, scale, opacity, rotation")
    property: Optional[str] = Field(None, description="Alias for property_name")
    value: float = Field(..., description="Target value for keyframe")
    easing: Optional[str] = Field("linear", description="Easing curve: linear, ease_in, ease_out, ease_in_out")


class GraphicsAnimationRequest(BaseModel):
    animation_type: Optional[str] = Field(None, description="fade | slide | scale")
    direction: Optional[str] = Field(None, description="Optional animation direction (left, right, up, down)")
    duration_seconds: Optional[float] = Field(None, ge=0.0, description="Animation duration in seconds")
    ease_in: Optional[bool] = Field(None, description="Whether to apply ease in")
    ease_out: Optional[bool] = Field(None, description="Whether to apply ease out")
    in_type: Optional[str] = Field(None, description="Entry transition: none, fade, slide_left, slide_right, slide_up, scale")
    out_type: Optional[str] = Field(None, description="Exit transition: none, fade, slide_left, slide_right, slide_up, scale")
    in_duration: Optional[float] = Field(None, ge=0.0, description="Entry duration in seconds")
    out_duration: Optional[float] = Field(None, ge=0.0, description="Exit duration in seconds")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_layer_keyframes(layer: GraphicsLayer) -> List[Dict[str, Any]]:
    raw = layer.keyframes
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, dict):
        return list(raw.get("keyframes", []))
    return []


def _set_layer_keyframes(layer: GraphicsLayer, keyframes: List[Dict[str, Any]]) -> None:
    raw = layer.keyframes
    if isinstance(raw, dict):
        data = dict(raw)
        data["keyframes"] = keyframes
        layer.keyframes = data
    else:
        layer.keyframes = {"keyframes": keyframes, "animation": {}}


def _get_layer_animation(layer: GraphicsLayer) -> Dict[str, Any]:
    raw = layer.keyframes
    if isinstance(raw, dict):
        return dict(raw.get("animation", {}))
    return {}


def _set_layer_animation(layer: GraphicsLayer, animation: Dict[str, Any]) -> None:
    raw = layer.keyframes
    kfs = _get_layer_keyframes(layer)
    layer.keyframes = {"keyframes": kfs, "animation": animation}


def _layer_to_dict(layer: GraphicsLayer) -> Dict[str, Any]:
    return {
        "id": str(layer.id),
        "timeline_id": str(layer.timeline_id),
        "layer_type": layer.layer_type.value if hasattr(layer.layer_type, "value") else str(layer.layer_type),
        "content": layer.content,
        "start_time": layer.start_time,
        "duration": layer.duration,
        "font_size": layer.font_size,
        "font_color": layer.font_color,
        "position_x": layer.position_x,
        "position_y": layer.position_y,
        "font_family": layer.font_family,
        "background_color": layer.background_color,
        "opacity": layer.opacity,
        "keyframes": _get_layer_keyframes(layer),
        "animation": _get_layer_animation(layer),
        "created_at": layer.created_at.isoformat() if layer.created_at else None,
        "updated_at": layer.updated_at.isoformat() if layer.updated_at else None,
    }


async def _sync_timeline_json(timeline: Timeline, db: AsyncSession) -> None:
    """Sync all graphics layers for this timeline into timeline.timeline_json['graphics_layers']."""
    stmt = (
        select(GraphicsLayer)
        .where(GraphicsLayer.timeline_id == timeline.id)
        .order_by(GraphicsLayer.start_time, GraphicsLayer.created_at)
    )
    res = await db.execute(stmt)
    layers = res.scalars().all()

    tl_json = dict(timeline.timeline_json or {})
    tl_json["graphics_layers"] = [_layer_to_dict(l) for l in layers]
    timeline.timeline_json = tl_json
    flag_modified(timeline, "timeline_json")


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/add-text", summary="Add a single text overlay layer")
async def add_text_layer(
    body: AddTextRequest = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Add a text overlay layer to the specified timeline."""
    try:
        tl_uuid = UUID(str(body.timeline_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid timeline_id UUID") from exc

    tl_res = await db.execute(select(Timeline).where(Timeline.id == tl_uuid))
    timeline = tl_res.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Timeline {body.timeline_id} not found")

    new_layer = GraphicsLayer(
        timeline_id=tl_uuid,
        layer_type=GraphicsLayerType.TEXT,
        content=body.text,
        start_time=body.start_time,
        duration=body.duration,
        font_size=body.font_size,
        font_color=body.font_color,
        position_x=body.position_x,
        position_y=body.position_y,
        font_family=body.font_family,
        background_color=body.background_color,
        opacity=body.opacity,
    )
    db.add(new_layer)
    await db.flush()

    await _sync_timeline_json(timeline, db)
    await db.commit()
    await db.refresh(new_layer)

    return {
        "status": "success",
        "layer": _layer_to_dict(new_layer),
    }


@router.post("/add-lower-third", summary="Add stacked lower-third text layers (Name and Title)")
async def add_lower_third(
    body: AddLowerThirdRequest = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Create two stacked text layers (speaker name + title banner) for lower-third broadcast overlay."""
    try:
        tl_uuid = UUID(str(body.timeline_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid timeline_id UUID") from exc

    tl_res = await db.execute(select(Timeline).where(Timeline.id == tl_uuid))
    timeline = tl_res.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Timeline {body.timeline_id} not found")

    # Layer 1: Speaker Name (Top line, bolder/larger)
    name_pos_y = max(0.05, body.position_y - 0.05)
    name_layer = GraphicsLayer(
        timeline_id=tl_uuid,
        layer_type=GraphicsLayerType.LOWER_THIRD,
        content=body.name,
        start_time=body.start_time,
        duration=body.duration,
        font_size=36,
        font_color="#FFFFFF",
        position_x=body.position_x,
        position_y=name_pos_y,
        font_family=body.font_family,
        background_color="0x000000@0.6",
        opacity=1.0,
    )
    db.add(name_layer)

    # Layer 2: Speaker Title / Subtitle (Bottom line, slightly smaller)
    title_layer = GraphicsLayer(
        timeline_id=tl_uuid,
        layer_type=GraphicsLayerType.LOWER_THIRD,
        content=body.title,
        start_time=body.start_time,
        duration=body.duration,
        font_size=24,
        font_color="#FACC15",
        position_x=body.position_x,
        position_y=body.position_y,
        font_family=body.font_family,
        background_color="0x000000@0.6",
        opacity=1.0,
    )
    db.add(title_layer)

    await db.flush()
    await _sync_timeline_json(timeline, db)
    await db.commit()
    await db.refresh(name_layer)
    await db.refresh(title_layer)

    return {
        "status": "success",
        "layers": [_layer_to_dict(name_layer), _layer_to_dict(title_layer)],
    }


@router.get("/{timeline_id}", summary="List all graphics layers for a timeline")
async def list_graphics_layers(
    timeline_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Retrieve all graphics and text overlay layers for the given timeline."""
    try:
        tl_uuid = UUID(str(timeline_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid timeline_id UUID") from exc

    stmt = (
        select(GraphicsLayer)
        .where(GraphicsLayer.timeline_id == tl_uuid)
        .order_by(GraphicsLayer.start_time, GraphicsLayer.created_at)
    )
    res = await db.execute(stmt)
    layers = res.scalars().all()

    return {
        "timeline_id": str(tl_uuid),
        "total": len(layers),
        "layers": [_layer_to_dict(l) for l in layers],
    }


@router.put("/{layer_id}", summary="Update a graphics layer")
async def update_graphics_layer(
    layer_id: str,
    body: UpdateLayerRequest = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Update properties of an existing text or lower third graphics layer."""
    try:
        layer_uuid = UUID(str(layer_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid layer_id UUID") from exc

    res = await db.execute(select(GraphicsLayer).where(GraphicsLayer.id == layer_uuid))
    layer = res.scalar_one_or_none()
    if not layer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Graphics layer {layer_id} not found")

    # Update supplied fields
    content_val = body.content if body.content is not None else body.text
    if content_val is not None:
        layer.content = content_val
    if body.start_time is not None:
        layer.start_time = body.start_time
    if body.duration is not None:
        layer.duration = body.duration
    if body.font_size is not None:
        layer.font_size = body.font_size
    if body.font_color is not None:
        layer.font_color = body.font_color
    if body.position_x is not None:
        layer.position_x = body.position_x
    if body.position_y is not None:
        layer.position_y = body.position_y
    if body.font_family is not None:
        layer.font_family = body.font_family
    if body.background_color is not None:
        layer.background_color = body.background_color
    if body.opacity is not None:
        layer.opacity = body.opacity

    # Sync to timeline
    tl_res = await db.execute(select(Timeline).where(Timeline.id == layer.timeline_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline:
        await _sync_timeline_json(timeline, db)

    await db.commit()
    await db.refresh(layer)

    return {
        "status": "success",
        "layer": _layer_to_dict(layer),
    }


@router.delete("/{layer_id}", summary="Delete a graphics layer")
async def delete_graphics_layer(
    layer_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Delete a graphics layer by its ID."""
    try:
        layer_uuid = UUID(str(layer_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid layer_id UUID") from exc

    res = await db.execute(select(GraphicsLayer).where(GraphicsLayer.id == layer_uuid))
    layer = res.scalar_one_or_none()
    if not layer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Graphics layer {layer_id} not found")

    tl_id = layer.timeline_id
    await db.delete(layer)

    # Sync to timeline
    tl_res = await db.execute(select(Timeline).where(Timeline.id == tl_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline:
        await _sync_timeline_json(timeline, db)

    await db.commit()

    return {
        "status": "success",
        "deleted_id": str(layer_uuid),
    }


# ---------------------------------------------------------------------------
# Keyframe & Animation Endpoints (Phase 14)
# ---------------------------------------------------------------------------

@router.post("/layers/{layer_id}/keyframes", summary="Add keyframe to graphics layer")
async def add_layer_keyframe(
    layer_id: str,
    body: GraphicsKeyframeRequest = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Save a keyframe to a graphics layer and return the updated layer."""
    try:
        layer_uuid = UUID(str(layer_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid layer_id UUID") from exc

    res = await db.execute(select(GraphicsLayer).where(GraphicsLayer.id == layer_uuid))
    layer = res.scalar_one_or_none()
    if not layer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Graphics layer {layer_id} not found")

    t_val = body.time_seconds if body.time_seconds is not None else body.time_offset
    if t_val is None:
        t_val = 0.0

    p_val = body.property_name if body.property_name is not None else body.property
    if not p_val:
        p_val = "opacity"

    kf_id = str(uuid.uuid4())
    new_kf = {
        "id": kf_id,
        "time_seconds": t_val,
        "time_offset": t_val,
        "property_name": p_val,
        "property": p_val,
        "value": body.value,
        "easing": body.easing or "linear",
    }

    keyframes = _get_layer_keyframes(layer)
    keyframes.append(new_kf)
    _set_layer_keyframes(layer, keyframes)
    flag_modified(layer, "keyframes")

    tl_res = await db.execute(select(Timeline).where(Timeline.id == layer.timeline_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline:
        await _sync_timeline_json(timeline, db)

    await db.commit()
    await db.refresh(layer)

    return {
        "status": "success",
        "keyframe": new_kf,
        "layer": _layer_to_dict(layer),
    }


@router.get("/layers/{layer_id}/keyframes", summary="List keyframes for graphics layer")
async def list_layer_keyframes(
    layer_id: str,
    db: AsyncSession = Depends(get_db),
):
    """List all keyframes associated with a graphics layer."""
    try:
        layer_uuid = UUID(str(layer_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid layer_id UUID") from exc

    res = await db.execute(select(GraphicsLayer).where(GraphicsLayer.id == layer_uuid))
    layer = res.scalar_one_or_none()
    if not layer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Graphics layer {layer_id} not found")

    keyframes = _get_layer_keyframes(layer)
    return {
        "layer_id": str(layer.id),
        "total": len(keyframes),
        "keyframes": keyframes,
    }


@router.delete("/layers/{layer_id}/keyframes/{keyframe_id}", summary="Delete keyframe from graphics layer")
async def delete_layer_keyframe(
    layer_id: str,
    keyframe_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Delete a single keyframe from a graphics layer by its keyframe ID."""
    try:
        layer_uuid = UUID(str(layer_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid layer_id UUID") from exc

    res = await db.execute(select(GraphicsLayer).where(GraphicsLayer.id == layer_uuid))
    layer = res.scalar_one_or_none()
    if not layer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Graphics layer {layer_id} not found")

    keyframes = _get_layer_keyframes(layer)
    orig_len = len(keyframes)
    keyframes = [kf for kf in keyframes if str(kf.get("id")) != str(keyframe_id)]

    if len(keyframes) == orig_len:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Keyframe {keyframe_id} not found")

    _set_layer_keyframes(layer, keyframes)
    flag_modified(layer, "keyframes")

    tl_res = await db.execute(select(Timeline).where(Timeline.id == layer.timeline_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline:
        await _sync_timeline_json(timeline, db)

    await db.commit()
    await db.refresh(layer)

    return {
        "status": "success",
        "deleted_keyframe_id": keyframe_id,
        "remaining": len(keyframes),
    }


@router.post("/layers/{layer_id}/animation", summary="Save animation config on graphics layer")
async def save_layer_animation(
    layer_id: str,
    body: GraphicsAnimationRequest = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Save animation configuration (fade/slide/scale, in/out durations) on a graphics layer."""
    try:
        layer_uuid = UUID(str(layer_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid layer_id UUID") from exc

    res = await db.execute(select(GraphicsLayer).where(GraphicsLayer.id == layer_uuid))
    layer = res.scalar_one_or_none()
    if not layer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Graphics layer {layer_id} not found")

    anim_config = {
        "animation_type": body.animation_type,
        "direction": body.direction,
        "duration_seconds": body.duration_seconds,
        "ease_in": body.ease_in,
        "ease_out": body.ease_out,
        "in_type": body.in_type or body.animation_type or "none",
        "out_type": body.out_type or "none",
        "in_duration": body.in_duration if body.in_duration is not None else (body.duration_seconds or 0.3),
        "out_duration": body.out_duration if body.out_duration is not None else (body.duration_seconds or 0.3),
    }

    _set_layer_animation(layer, anim_config)
    flag_modified(layer, "keyframes")

    tl_res = await db.execute(select(Timeline).where(Timeline.id == layer.timeline_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline:
        await _sync_timeline_json(timeline, db)

    await db.commit()
    await db.refresh(layer)

    return {
        "status": "success",
        "animation": anim_config,
        "layer": _layer_to_dict(layer),
    }


@router.get("/layers/{layer_id}/animation", summary="Get animation config for graphics layer")
async def get_layer_animation_config(
    layer_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Retrieve the animation configuration for a graphics layer."""
    try:
        layer_uuid = UUID(str(layer_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid layer_id UUID") from exc

    res = await db.execute(select(GraphicsLayer).where(GraphicsLayer.id == layer_uuid))
    layer = res.scalar_one_or_none()
    if not layer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Graphics layer {layer_id} not found")

    return {
        "layer_id": str(layer.id),
        "animation": _get_layer_animation(layer),
    }

