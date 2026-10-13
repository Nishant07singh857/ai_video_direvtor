"""
Effects API — Phase 16
Endpoints:
  POST   /api/v1/effects/apply
  GET    /api/v1/effects/presets
  DELETE /api/v1/effects/{effect_id}
  GET    /api/v1/effects/clip/{clip_id}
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
from app.models.effects import Effect, EffectType
from app.models.phase4 import Timeline

router = APIRouter()


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------

class ApplyEffectRequest(BaseModel):
    clip_id: str = Field(..., description="Target clip ID")
    effect_type: str = Field(..., description="Effect type: blur, sharpen, vignette, glow, film_grain, speed_ramp")
    intensity: Optional[float] = Field(None, description="Intensity or primary parameter value")
    params: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Additional custom parameters")
    timeline_id: Optional[str] = Field(None, description="Optional timeline ID")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _effect_to_dict(effect: Effect) -> Dict[str, Any]:
    params = effect.parameters or {}
    intensity = params.get("intensity")
    return {
        "id": str(effect.id),
        "timeline_id": str(effect.timeline_id),
        "clip_id": effect.track_item_id,
        "effect_type": effect.effect_type.value if hasattr(effect.effect_type, "value") else str(effect.effect_type),
        "intensity": intensity,
        "parameters": params,
        "order": effect.order,
        "cpu_gpu_capable": effect.cpu_gpu_capable,
        "created_at": effect.created_at.isoformat() if effect.created_at else None,
        "updated_at": effect.updated_at.isoformat() if effect.updated_at else None,
    }


async def _find_timeline(timeline_id: Optional[str], clip_id: str, db: AsyncSession) -> Optional[Timeline]:
    """Find the timeline either by explicit ID or by searching clips."""
    if timeline_id:
        try:
            tl_uuid = UUID(str(timeline_id))
            tl_res = await db.execute(select(Timeline).where(Timeline.id == tl_uuid))
            tl = tl_res.scalar_one_or_none()
            if tl:
                return tl
        except (ValueError, AttributeError):
            pass

    # Search for timeline containing clip_id in tracks
    result = await db.execute(select(Timeline))
    timelines = result.scalars().all()
    for tl in timelines:
        tl_json = tl.timeline_json or {}
        for track in tl_json.get("tracks", []):
            for clip in track.get("clips", []):
                if str(clip.get("id")) == str(clip_id):
                    return tl

    return timelines[0] if timelines else None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/presets", summary="Get standard effect presets")
def get_effect_presets():
    """Retrieve available built-in presets for video effects."""
    return {
        "presets": [
            {
                "id": "gaussian-blur-light",
                "name": "Soft Blur",
                "effect_type": "blur",
                "intensity": 3,
                "params": {"radius": 3},
                "description": "Subtle background or aesthetic softening",
            },
            {
                "id": "gaussian-blur-heavy",
                "name": "Heavy Blur",
                "effect_type": "blur",
                "intensity": 10,
                "params": {"radius": 10},
                "description": "Strong defocus blur",
            },
            {
                "id": "subtle-sharpen",
                "name": "Subtle Clarity",
                "effect_type": "sharpen",
                "intensity": 1.2,
                "params": {"luma_amount": 1.2},
                "description": "Enhance fine edges and textures",
            },
            {
                "id": "high-sharpen",
                "name": "Crisp Detail",
                "effect_type": "sharpen",
                "intensity": 2.5,
                "params": {"luma_amount": 2.5},
                "description": "High definition edge sharpness",
            },
            {
                "id": "cinematic-vignette",
                "name": "Cinematic Vignette",
                "effect_type": "vignette",
                "intensity": 0.6,
                "params": {"intensity": 0.6},
                "description": "Dark gradient vignette around frame edges",
            },
            {
                "id": "dreamy-glow",
                "name": "Dreamy Glow",
                "effect_type": "glow",
                "intensity": 12,
                "params": {"radius": 12},
                "description": "Ethereal highlight bloom and soft diffusion",
            },
            {
                "id": "vintage-film-grain",
                "name": "16mm Film Grain",
                "effect_type": "film_grain",
                "intensity": 20,
                "params": {"intensity": 20},
                "description": "Authentic analog film grain texture",
            },
            {
                "id": "heavy-film-grain",
                "name": "35mm Dirty Grain",
                "effect_type": "film_grain",
                "intensity": 45,
                "params": {"intensity": 45},
                "description": "Rough gritty analog grain",
            },
            {
                "id": "speed-slow-motion",
                "name": "Slow Motion (0.5x)",
                "effect_type": "speed_ramp",
                "intensity": 2.0,
                "params": {"factor": 2.0},
                "description": "Half-speed slow motion playback",
            },
            {
                "id": "speed-fast-forward",
                "name": "Hyperlapse (2.0x)",
                "effect_type": "speed_ramp",
                "intensity": 0.5,
                "params": {"factor": 0.5},
                "description": "Double speed fast motion playback",
            },
        ]
    }


@router.post("/apply", summary="Apply effect to a clip")
async def apply_effect(
    body: ApplyEffectRequest = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """
    Apply a video effect (blur, sharpen, vignette, glow, film_grain, speed_ramp)
    to a clip on the timeline.
    """
    try:
        etype = EffectType(body.effect_type)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported effect_type '{body.effect_type}'. Supported: blur, sharpen, vignette, glow, film_grain, speed_ramp",
        ) from exc

    timeline = await _find_timeline(body.timeline_id, body.clip_id, db)
    if not timeline:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Timeline not found for clip '{body.clip_id}'",
        )

    # Prepare parameter payload
    params = dict(body.params or {})
    if body.intensity is not None:
        params["intensity"] = body.intensity
    elif "intensity" not in params:
        # Default intensities per effect
        defaults = {
            EffectType.BLUR: 4.0,
            EffectType.SHARPEN: 1.5,
            EffectType.VIGNETTE: 0.5,
            EffectType.GLOW: 10.0,
            EffectType.FILM_GRAIN: 20.0,
            EffectType.SPEED_RAMP: 1.0,
        }
        params["intensity"] = defaults.get(etype, 1.0)

    # Save to Effect database model
    new_effect = Effect(
        timeline_id=timeline.id,
        track_item_id=str(body.clip_id),
        effect_type=etype,
        parameters=params,
        cpu_gpu_capable=True,
        order=0,
    )
    db.add(new_effect)
    await db.flush()

    # Synchronize into timeline_json clip properties
    if timeline.timeline_json:
        timeline_dict = dict(timeline.timeline_json)
        updated = False
        for track in timeline_dict.get("tracks", []):
            for clip in track.get("clips", []):
                if str(clip.get("id")) == str(body.clip_id):
                    clip_effects = list(clip.get("effects") or [])
                    clip_effects.append({
                        "id": str(new_effect.id),
                        "type": etype.value,
                        "intensity": params.get("intensity"),
                        "params": params,
                    })
                    clip["effects"] = clip_effects
                    updated = True
        if updated:
            timeline.timeline_json = timeline_dict
            flag_modified(timeline, "timeline_json")

    await db.commit()
    await db.refresh(new_effect)

    return {
        "status": "success",
        "effect": _effect_to_dict(new_effect),
    }


@router.get("/clip/{clip_id}", summary="Get active effects for a clip")
async def get_clip_effects(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Retrieve all effects currently applied to the specified clip."""
    stmt = (
        select(Effect)
        .where(Effect.track_item_id == str(clip_id))
        .order_by(Effect.order, Effect.created_at)
    )
    res = await db.execute(stmt)
    effects = res.scalars().all()

    return {
        "clip_id": str(clip_id),
        "total": len(effects),
        "effects": [_effect_to_dict(e) for e in effects],
    }


@router.delete("/{effect_id}", summary="Delete an effect")
async def delete_effect(
    effect_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Delete an applied effect by ID and remove it from timeline rendering."""
    try:
        eff_uuid = UUID(str(effect_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid effect_id UUID",
        ) from exc

    res = await db.execute(select(Effect).where(Effect.id == eff_uuid))
    effect = res.scalar_one_or_none()
    if not effect:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Effect '{effect_id}' not found",
        )

    tl_id = effect.timeline_id
    clip_id = effect.track_item_id

    await db.delete(effect)

    # Sync removal to timeline_json
    tl_res = await db.execute(select(Timeline).where(Timeline.id == tl_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline and timeline.timeline_json:
        timeline_dict = dict(timeline.timeline_json)
        updated = False
        for track in timeline_dict.get("tracks", []):
            for clip in track.get("clips", []):
                if str(clip.get("id")) == str(clip_id):
                    clip_effects = list(clip.get("effects") or [])
                    new_effects = [e for e in clip_effects if str(e.get("id")) != str(effect_id)]
                    if len(new_effects) != len(clip_effects):
                        clip["effects"] = new_effects
                        updated = True
        if updated:
            timeline.timeline_json = timeline_dict
            flag_modified(timeline, "timeline_json")

    await db.commit()

    return {
        "status": "success",
        "deleted_id": str(eff_uuid),
    }
