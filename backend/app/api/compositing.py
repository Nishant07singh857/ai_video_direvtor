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
import asyncio
import io
import os

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.phase4 import Timeline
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
    If the timeline has active clips with accessible video media files on disk,
    the active clip frame is extracted with any chroma-key filters applied.
    Otherwise, generates a clean 1280x720 video frame using FFmpeg lavfi color source.
    """
    target_clip = None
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
            end = float(clip.get("timeline_end", clip.get("end", 0.0)))
            if start <= time_seconds <= end:
                source = clip.get("source", {})
                possible_paths = [
                    source.get("file_path"),
                    source.get("storage_key"),
                    clip.get("file_path"),
                    clip.get("source_path"),
                    clip.get("path"),
                ]
                found_path = None
                for p in possible_paths:
                    if p and os.path.isfile(str(p)):
                        found_path = str(p)
                        break
                if not found_path and source.get("storage_key"):
                    try:
                        from app.services.storage import get_storage_service
                        sp = get_storage_service().get_path(source["storage_key"])
                        if os.path.isfile(sp):
                            found_path = sp
                    except Exception:
                        pass

                if found_path:
                    target_clip = clip
                    target_source_path = found_path
                    source_start = float(clip.get("source_start", 0.0))
                    target_offset = max(0.0, source_start + (time_seconds - start))

                    ck = clip.get("chroma_key") or clip.get("chromakey")
                    if not ck and clip.get("chroma_key_color"):
                        ck = {"color": clip.get("chroma_key_color")}
                    if ck and ck.get("color"):
                        c = str(ck["color"]).replace("#", "0x")
                        sim = ck.get("similarity", 0.3)
                        bl = ck.get("blend", 0.1)
                        chroma_filter = f"colorkey={c}:{sim}:{bl}"
                    break
        if target_source_path:
            break

    # If valid media file on disk found, extract single frame using FFmpeg
    if target_source_path:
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
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await proc.communicate()
            if proc.returncode == 0 and stdout:
                return stdout
        except Exception:
            pass

    # Fallback: Generate 1280x720 JPEG frame via FFmpeg lavfi color source
    fallback_cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", "color=c=black:s=1280x720:d=1",
        "-vframes", "1",
        "-update", "1",
        "-f", "image2",
        "-vcodec", "mjpeg",
        "pipe:1",
    ]
    proc = await asyncio.create_subprocess_exec(
        *fallback_cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await proc.communicate()
    if stdout:
        return stdout

    raise RuntimeError("FFmpeg failed to generate preview frame")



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


@router.post("/chroma-key", summary="Configure chroma key green/blue screen removal")
async def update_clip_chroma_key(
    body: ChromaKeyRequest = Body(...),
    db: AsyncSession = Depends(get_db),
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
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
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
):
    """
    Render and return a single JPEG frame preview of the specified timeline at time_seconds
    using FFmpeg.
    """
    timeline = None
    try:
        val_uuid = UUID(str(timeline_id))
        stmt = select(Timeline).where(Timeline.id == val_uuid)
        res = await db.execute(stmt)
        timeline = res.scalar_one_or_none()
    except (ValueError, AttributeError):
        pass

    if not timeline:
        stmt = select(Timeline)
        res = await db.execute(stmt)
        for tl in res.scalars().all():
            if str(tl.id) == str(timeline_id):
                timeline = tl
                break

    if not timeline:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Timeline '{timeline_id}' not found",
        )

    try:
        frame_bytes = await render_timeline_preview_frame(timeline, time_seconds)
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
