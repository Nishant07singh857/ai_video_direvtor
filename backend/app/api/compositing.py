"""
Compositing API — Phase 13
Endpoints:
  POST /api/v1/compositing/blend-mode
  POST /api/v1/compositing/picture-in-picture
  GET  /api/v1/compositing/{clip_id}
"""

from __future__ import annotations

import asyncio
import io
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional, Union
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.phase4 import Timeline
from app.models.project import Project
from app.models.user import User
from app.services.media_resolver import _is_under_root
from app.services.compositing_service import (
    CompositingService,
    apply_blend_mode,
    apply_chroma_key,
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


class ChromaKeyRequest(BaseModel):
    clip_id: str
    color: str = Field("#00FF00", description="Chroma key color (hex, e.g. #00FF00)")
    similarity: Optional[float] = Field(0.3, ge=0.0, le=1.0, description="Similarity threshold (0.0 to 1.0)")
    blend: Optional[float] = Field(0.1, ge=0.0, le=1.0, description="Blend/softness threshold (0.0 to 1.0)")


class PictureInPictureRequest(BaseModel):
    timeline_id: str
    main_clip_id: str
    overlay_clip_id: str
    position: Any = Field("top-right", description="Position preset (top-right, bottom-right, etc.) or {x, y}")
    size: Any = Field(0.3, description="Size preset (small, medium, large) or scale multiplier")


# ---------------------------------------------------------------------------
# Frame Rendering Helper
# ---------------------------------------------------------------------------

async def render_timeline_preview_frame(timeline: Timeline, time_seconds: float) -> bytes:
    """
    Render a single JPEG frame at time_seconds for the given timeline using FFmpeg.
    Requires a playable video media file on disk contained under MEDIA_STORAGE_ROOT.
    """
    from app.services.storage import get_storage_service

    storage = get_storage_service()
    storage_root = Path(getattr(storage, "root", None) or settings.MEDIA_STORAGE_ROOT).resolve()

    target_source_path = None
    target_offset = 0.0
    chroma_filter = None

    timeline_json = timeline.timeline_json or {}
    tracks = timeline_json.get("tracks", [])

    # Find the active clip at time_seconds (inspect overlay/higher tracks first)
    for track in reversed(tracks):
        track_type = track.get("type", "video")
        if track_type != "video":
            continue
        for clip in track.get("clips", []):
            start = float(clip.get("timeline_start", clip.get("start", 0.0)))
            dur = float(clip.get("timeline_duration", clip.get("duration", 0.0)))
            end = float(clip.get("timeline_end", clip.get("end", start + dur)))
            if start <= time_seconds <= end:
                source = clip.get("source", {})
                found_path = None
                if source.get("storage_key"):
                    sp = Path(storage.get_path(source["storage_key"])).resolve()
                    if _is_under_root(sp, storage_root) and sp.is_file():
                        found_path = str(sp)
                if not found_path:
                    for raw_p in (
                        source.get("file_path"),
                        clip.get("file_path"),
                        clip.get("source_path"),
                        clip.get("path"),
                    ):
                        if not raw_p:
                            continue
                        try:
                            cand = Path(str(raw_p))
                            if not cand.is_absolute():
                                cand = (storage_root / cand).resolve()
                            else:
                                cand = cand.resolve()
                            if _is_under_root(cand, storage_root) and cand.is_file():
                                found_path = str(cand)
                                break
                        except (OSError, ValueError):
                            continue

                if found_path:
                    target_source_path = found_path
                    source_start = float(clip.get("source_start", 0.0))
                    target_offset = max(0.0, source_start + (time_seconds - start))

                    props = clip.get("properties") or {}
                    ck = props.get("chroma_key") or clip.get("chroma_key") or clip.get("chromakey")
                    if not ck and (props.get("chroma_key_color") or clip.get("chroma_key_color")):
                        ck = {"color": props.get("chroma_key_color") or clip.get("chroma_key_color")}
                    if ck and ck.get("color"):
                        raw_col = str(ck["color"]).strip()
                        if re.fullmatch(r"#?[0-9a-fA-F]{6}", raw_col):
                            c_hex = raw_col.lstrip("#")
                            sim = max(0.01, min(1.0, float(ck.get("similarity", 0.3))))
                            bl = max(0.0, min(1.0, float(ck.get("blend", 0.1))))
                            chroma_filter = f"colorkey=0x{c_hex}:{sim:.3f}:{bl:.3f}"
                    break
        if target_source_path:
            break

    if not target_source_path:
        raise FileNotFoundError("No playable clip media file found for timeline preview")

    cmd = [
        "ffmpeg", "-y",
        "-ss", f"{target_offset:.4f}",
        "-i", target_source_path,
    ]
    if chroma_filter:
        cmd.extend(["-vf", chroma_filter])
    cmd.extend([
        "-vframes", "1",
        "-update", "1",
        "-f", "image2",
        "-vcodec", "mjpeg",
        "pipe:1",
    ])
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode == 0 and stdout:
        return stdout

    raise RuntimeError(f"FFmpeg failed to generate preview frame: {stderr.decode(errors='replace')[-200:]}")



# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/", summary="Compositing service info")
def get_compositing_info(current_user: User = Depends(get_current_user)):
    """Return compositing subsystem status."""
    return service.get_info()


@router.post("/blend-mode", summary="Apply blend mode and opacity to a clip")
async def update_clip_blend_mode(
    body: BlendModeRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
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
            user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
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
    current_user: User = Depends(get_current_user),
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
            user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to apply picture-in-picture: {str(exc)}",
        ) from exc

    return result


@router.post("/chroma-key", summary="Configure chroma key green/blue screen removal")
async def update_clip_chroma_key(
    body: ChromaKeyRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Set chroma key parameters (color, similarity, blend) for a clip on the timeline,
    persisting into ClipCompositing model and timeline clip state.
    """
    try:
        comp = await apply_chroma_key(
            clip_id=body.clip_id,
            color=body.color,
            similarity=body.similarity if body.similarity is not None else 0.3,
            blend=body.blend if body.blend is not None else 0.1,
            db=db,
            user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to apply chroma key: {str(exc)}",
        ) from exc

    mode_val = comp.blend_mode.value if hasattr(comp.blend_mode, "value") else str(comp.blend_mode)
    return {
        "status": "success",
        "clip_id": body.clip_id,
        "chroma_key": {
            "color": comp.chroma_key_color or body.color,
            "similarity": body.similarity,
            "blend": body.blend,
        },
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
            "chroma_key_color": comp.chroma_key_color,
        },
    }


@router.get("/preview-frame/{timeline_id}", summary="Render a single frame preview of a timeline")
async def get_timeline_preview_frame(
    timeline_id: str,
    time_seconds: float = Query(0.0, ge=0.0, description="Timeline timestamp in seconds"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Render and return a single JPEG frame preview of the specified timeline at time_seconds
    using FFmpeg.
    """
    timeline = None
    try:
        val_uuid = UUID(str(timeline_id))
        stmt = (
            select(Timeline)
            .join(Project, Project.id == Timeline.project_id)
            .where(Timeline.id == val_uuid, Project.user_id == current_user.id)
        )
        res = await db.execute(stmt)
        timeline = res.scalar_one_or_none()
    except (ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid timeline_id UUID",
        )

    if not timeline:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Timeline '{timeline_id}' not found",
        )

    try:
        frame_bytes = await render_timeline_preview_frame(timeline, time_seconds)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to render preview frame: {str(exc)}",
        ) from exc

    return StreamingResponse(io.BytesIO(frame_bytes), media_type="image/jpeg")


@router.get("/{clip_id}", summary="Get compositing settings for a clip")
async def get_clip_compositing_endpoint(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve compositing and transform parameters for a specified clip."""
    try:
        comp_data = await get_clip_compositing(clip_id=clip_id, db=db, user_id=current_user.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve compositing settings: {str(exc)}",
        ) from exc
    return comp_data
