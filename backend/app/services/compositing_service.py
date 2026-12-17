"""
Compositing Service — Phase 13
Manages clip blending, opacity, transforms, and Picture-in-Picture (PiP) overlays.
Integrates with ClipCompositing model and Timeline representations.
"""

from __future__ import annotations

import copy
import uuid
from typing import Any, Dict, Optional, Union
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.compositing import ClipCompositing, BlendMode
from app.models.phase4 import Timeline
from app.models.project import Project


def _normalize_opacity(opacity: Union[float, int]) -> float:
    """Normalize and clamp opacity to [0.0, 1.0]."""
    val = float(opacity)
    if val > 1.0 and val <= 100.0:
        val = val / 100.0
    return max(0.0, min(1.0, val))


def _resolve_blend_mode(blend_mode: Union[str, BlendMode]) -> BlendMode:
    """Resolve string or enum to BlendMode."""
    if isinstance(blend_mode, BlendMode):
        return blend_mode
    try:
        return BlendMode(str(blend_mode))
    except Exception:
        # Fallback to normal if invalid
        return BlendMode.NORMAL


def _clip_properties(clip: Dict[str, Any]) -> Dict[str, Any]:
    """Canonical clip["properties"] dict, lifting legacy top-level keys.

    The render compiler reads only properties, so compositing writes must
    land there; any legacy top-level value is migrated, never dropped.
    """
    props = dict(clip.get("properties") or {}) if isinstance(clip.get("properties"), dict) else {}
    for key in ("blend_mode", "opacity", "chroma_key", "chroma_key_color",
                "position_x", "position_y", "scale_x", "scale_y", "rotation", "pip_parent"):
        if key in clip and clip[key] is not None and key not in props:
            props[key] = clip[key]
        clip.pop(key, None)
    clip["properties"] = props
    return props


async def _find_timeline_for_clip(
    clip_id: str,
    db: AsyncSession,
    user_id: Optional[UUID] = None,
) -> Optional[Timeline]:
    """Search for a Timeline that contains a clip with the given ID."""
    stmt = select(Timeline)
    if user_id is not None:
        stmt = stmt.join(Project, Project.id == Timeline.project_id).where(Project.user_id == user_id)
    result = await db.execute(stmt)
    timelines = result.scalars().all()
    for tl in timelines:
        tl_json = tl.timeline_json or {}
        for track in tl_json.get("tracks", []):
            for clip in track.get("clips", []):
                if str(clip.get("id")) == str(clip_id):
                    return tl
    return None


async def _get_or_create_clip_compositing(
    clip_id: str,
    db: AsyncSession,
    timeline_id: Optional[Union[str, UUID]] = None,
    user_id: Optional[UUID] = None,
) -> ClipCompositing:
    """Retrieve existing ClipCompositing or create a new one."""
    # 1. Try track_item_id match (scoped to owner when user_id provided)
    stmt = select(ClipCompositing).where(ClipCompositing.track_item_id == str(clip_id))
    if user_id is not None:
        stmt = (
            stmt.join(Timeline, Timeline.id == ClipCompositing.timeline_id)
            .join(Project, Project.id == Timeline.project_id)
            .where(Project.user_id == user_id)
        )
    result = await db.execute(stmt)
    comp = result.scalars().first()
    if comp:
        return comp

    # 2. Try primary key id match
    try:
        val_uuid = UUID(str(clip_id))
        stmt = select(ClipCompositing).where(ClipCompositing.id == val_uuid)
        if user_id is not None:
            stmt = (
                stmt.join(Timeline, Timeline.id == ClipCompositing.timeline_id)
                .join(Project, Project.id == Timeline.project_id)
                .where(Project.user_id == user_id)
            )
        result = await db.execute(stmt)
        comp = result.scalars().first()
        if comp:
            return comp
    except (ValueError, AttributeError):
        pass

    # 3. Create new record
    resolved_timeline_id = None
    if timeline_id:
        try:
            tl_uuid = UUID(str(timeline_id))
            tl_stmt = select(Timeline).where(Timeline.id == tl_uuid)
            if user_id is not None:
                tl_stmt = tl_stmt.join(Project, Project.id == Timeline.project_id).where(Project.user_id == user_id)
            tl_row = (await db.execute(tl_stmt)).scalar_one_or_none()
            if tl_row:
                resolved_timeline_id = tl_row.id
        except (ValueError, AttributeError):
            pass

    if not resolved_timeline_id:
        tl = await _find_timeline_for_clip(clip_id, db, user_id=user_id)
        if tl:
            resolved_timeline_id = tl.id

    if not resolved_timeline_id:
        raise ValueError(f"Clip '{clip_id}' cannot be mapped to any accessible Timeline")

    new_comp = ClipCompositing(
        timeline_id=resolved_timeline_id,
        track_item_id=str(clip_id),
        position_x=0.0,
        position_y=0.0,
        scale_x=1.0,
        scale_y=1.0,
        rotation=0.0,
        opacity=1.0,
        blend_mode=BlendMode.NORMAL,
    )
    db.add(new_comp)
    await db.flush()
    return new_comp


async def apply_blend_mode(
    clip_id: str,
    blend_mode: Union[str, BlendMode],
    opacity: Optional[float] = None,
    db: Optional[AsyncSession] = None,
    user_id: Optional[UUID] = None,
) -> ClipCompositing:
    """
    Apply a blend mode and optional opacity to a clip, updating ClipCompositing model
    and syncing with timeline clip properties.
    """
    if db is None:
        raise ValueError("Database session 'db' is required")

    mode_enum = _resolve_blend_mode(blend_mode)
    comp = await _get_or_create_clip_compositing(clip_id, db, user_id=user_id)
    comp.blend_mode = mode_enum

    if opacity is not None:
        comp.opacity = _normalize_opacity(opacity)

    # Sync into timeline_json if available
    tl_res = await db.execute(select(Timeline).where(Timeline.id == comp.timeline_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline and timeline.timeline_json:
        timeline_dict = copy.deepcopy(dict(timeline.timeline_json))
        updated = False
        for track in timeline_dict.get("tracks", []):
            for clip in track.get("clips", []):
                if str(clip.get("id")) == str(clip_id):
                    props = _clip_properties(clip)
                    props["blend_mode"] = mode_enum.value
                    if opacity is not None:
                        props["opacity"] = comp.opacity
                    updated = True
        if updated:
            timeline.timeline_json = timeline_dict
            flag_modified(timeline, "timeline_json")

    await db.commit()
    await db.refresh(comp)
    return comp


async def set_clip_opacity(
    clip_id: str,
    opacity: float,
    db: AsyncSession,
) -> ClipCompositing:
    """Set clip opacity (0.0 to 1.0) on ClipCompositing model and timeline."""
    if db is None:
        raise ValueError("Database session 'db' is required")

    norm_opacity = _normalize_opacity(opacity)
    comp = await _get_or_create_clip_compositing(clip_id, db)
    comp.opacity = norm_opacity

    # Sync to timeline
    tl_res = await db.execute(select(Timeline).where(Timeline.id == comp.timeline_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline and timeline.timeline_json:
        timeline_dict = copy.deepcopy(dict(timeline.timeline_json))
        updated = False
        for track in timeline_dict.get("tracks", []):
            for clip in track.get("clips", []):
                if str(clip.get("id")) == str(clip_id):
                    _clip_properties(clip)["opacity"] = norm_opacity
                    updated = True
        if updated:
            timeline.timeline_json = timeline_dict
            flag_modified(timeline, "timeline_json")

    await db.commit()
    await db.refresh(comp)
    return comp


async def apply_picture_in_picture(
    timeline_id: Union[str, UUID],
    main_clip_id: str,
    overlay_clip_id: str,
    position: Any,
    size: Any,
    db: AsyncSession,
    user_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """
    Save Picture-in-Picture (PiP) overlay relationship on the timeline
    and update ClipCompositing transform values.
    """
    if db is None:
        raise ValueError("Database session 'db' is required")

    tl_uuid = UUID(str(timeline_id))
    tl_stmt = select(Timeline).where(Timeline.id == tl_uuid)
    if user_id is not None:
        tl_stmt = tl_stmt.join(Project, Project.id == Timeline.project_id).where(Project.user_id == user_id)
    tl_res = await db.execute(tl_stmt)
    timeline = tl_res.scalar_one_or_none()
    if not timeline:
        raise ValueError(f"Timeline {timeline_id} not found")

    # Resolve position coordinates (normalized or pixel offset)
    pos_x, pos_y = 0.35, -0.35
    if isinstance(position, str):
        pos_str = position.lower().replace("-", "_").replace(" ", "_")
        if "top_right" in pos_str or pos_str == "tr":
            pos_x, pos_y = 0.35, -0.35
        elif "top_left" in pos_str or pos_str == "tl":
            pos_x, pos_y = -0.35, -0.35
        elif "bottom_right" in pos_str or pos_str == "br":
            pos_x, pos_y = 0.35, 0.35
        elif "bottom_left" in pos_str or pos_str == "bl":
            pos_x, pos_y = -0.35, 0.35
        elif "center" in pos_str:
            pos_x, pos_y = 0.0, 0.0
    elif isinstance(position, dict):
        pos_x = float(position.get("x", position.get("position_x", 0.35)))
        pos_y = float(position.get("y", position.get("position_y", -0.35)))
    elif isinstance(position, (list, tuple)) and len(position) >= 2:
        pos_x, pos_y = float(position[0]), float(position[1])

    # Resolve scale factor
    scale = 0.3
    if isinstance(size, (int, float)):
        scale = float(size)
        if scale > 1.0 and scale <= 100.0:
            scale = scale / 100.0
    elif isinstance(size, str):
        s_str = size.lower()
        if "small" in s_str:
            scale = 0.25
        elif "medium" in s_str:
            scale = 0.35
        elif "large" in s_str:
            scale = 0.5
        else:
            try:
                scale = float(size)
                if scale > 1.0 and scale <= 100.0:
                    scale = scale / 100.0
            except ValueError:
                scale = 0.3
    elif isinstance(size, dict):
        scale = float(size.get("scale", size.get("size", 0.3)))

    # Fetch or create overlay ClipCompositing
    comp = await _get_or_create_clip_compositing(overlay_clip_id, db, timeline_id=tl_uuid, user_id=user_id)
    comp.position_x = pos_x
    comp.position_y = pos_y
    comp.scale_x = scale
    comp.scale_y = scale

    # Record PiP relationship in timeline_json
    timeline_dict = copy.deepcopy(dict(timeline.timeline_json or {}))
    pip_list = list(timeline_dict.get("pip_relationships") or [])
    pip_list = [p for p in pip_list if str(p.get("overlay_clip_id")) != str(overlay_clip_id)]

    pip_rel = {
        "main_clip_id": str(main_clip_id),
        "overlay_clip_id": str(overlay_clip_id),
        "position": position,
        "size": size,
        "position_x": pos_x,
        "position_y": pos_y,
        "scale_x": scale,
        "scale_y": scale,
    }
    pip_list.append(pip_rel)
    timeline_dict["pip_relationships"] = pip_list

    # Update overlay clip transform in tracks
    for track in timeline_dict.get("tracks", []):
        for clip in track.get("clips", []):
            if str(clip.get("id")) == str(overlay_clip_id):
                props = _clip_properties(clip)
                props["position_x"] = pos_x
                props["position_y"] = pos_y
                props["scale_x"] = scale
                props["scale_y"] = scale
                props["pip_parent"] = str(main_clip_id)

    timeline.timeline_json = timeline_dict
    flag_modified(timeline, "timeline_json")

    await db.commit()
    await db.refresh(comp)
    await db.refresh(timeline)

    return {
        "status": "success",
        "timeline_id": str(tl_uuid),
        "main_clip_id": str(main_clip_id),
        "overlay_clip_id": str(overlay_clip_id),
        "position_x": pos_x,
        "position_y": pos_y,
        "scale_x": scale,
        "scale_y": scale,
        "compositing_id": str(comp.id),
        "pip": pip_rel,
    }


async def get_clip_compositing(
    clip_id: str,
    db: AsyncSession,
    user_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """Retrieve compositing settings for a clip."""
    if db is None:
        raise ValueError("Database session 'db' is required")

    stmt = select(ClipCompositing).where(ClipCompositing.track_item_id == str(clip_id))
    if user_id is not None:
        stmt = (
            stmt.join(Timeline, Timeline.id == ClipCompositing.timeline_id)
            .join(Project, Project.id == Timeline.project_id)
            .where(Project.user_id == user_id)
        )
    result = await db.execute(stmt)
    comp = result.scalars().first()

    if not comp:
        try:
            val_uuid = UUID(str(clip_id))
            stmt = select(ClipCompositing).where(ClipCompositing.id == val_uuid)
            if user_id is not None:
                stmt = (
                    stmt.join(Timeline, Timeline.id == ClipCompositing.timeline_id)
                    .join(Project, Project.id == Timeline.project_id)
                    .where(Project.user_id == user_id)
                )
            result = await db.execute(stmt)
            comp = result.scalars().first()
        except (ValueError, AttributeError):
            pass

    if comp:
        return {
            "id": str(comp.id),
            "timeline_id": str(comp.timeline_id),
            "track_item_id": comp.track_item_id,
            "position_x": comp.position_x,
            "position_y": comp.position_y,
            "scale_x": comp.scale_x,
            "scale_y": comp.scale_y,
            "rotation": comp.rotation,
            "opacity": comp.opacity,
            "blend_mode": comp.blend_mode.value if hasattr(comp.blend_mode, "value") else str(comp.blend_mode),
            "chroma_key_color": comp.chroma_key_color,
            "created_at": comp.created_at.isoformat() if comp.created_at else None,
            "updated_at": comp.updated_at.isoformat() if comp.updated_at else None,
        }

    # Return default settings if none saved yet
    return {
        "id": None,
        "timeline_id": None,
        "track_item_id": str(clip_id),
        "position_x": 0.0,
        "position_y": 0.0,
        "scale_x": 1.0,
        "scale_y": 1.0,
        "rotation": 0.0,
        "opacity": 1.0,
        "blend_mode": "normal",
        "chroma_key_color": None,
    }


async def apply_chroma_key(
    clip_id: str,
    color: str,
    similarity: float = 0.3,
    blend: float = 0.1,
    db: Optional[AsyncSession] = None,
    user_id: Optional[UUID] = None,
) -> ClipCompositing:
    """
    Configure chroma key (green screen / color key) parameters for a clip,
    updating ClipCompositing and timeline_json.
    """
    if db is None:
        raise ValueError("Database session 'db' is required")

    comp = await _get_or_create_clip_compositing(clip_id, db, user_id=user_id)
    clean_color = color if color.startswith("#") else f"#{color}"
    comp.chroma_key_color = clean_color

    tl_res = await db.execute(select(Timeline).where(Timeline.id == comp.timeline_id))
    timeline = tl_res.scalar_one_or_none()
    if timeline and timeline.timeline_json:
        timeline_dict = copy.deepcopy(dict(timeline.timeline_json))
        updated = False
        for track in timeline_dict.get("tracks", []):
            for clip in track.get("clips", []):
                if str(clip.get("id")) == str(clip_id):
                    props = _clip_properties(clip)
                    props["chroma_key"] = {
                        "color": clean_color,
                        "similarity": similarity,
                        "blend": blend,
                    }
                    props["chroma_key_color"] = clean_color
                    updated = True
        if updated:
            timeline.timeline_json = timeline_dict
            flag_modified(timeline, "timeline_json")

    await db.commit()
    await db.refresh(comp)
    return comp


class CompositingService:
    """Service wrapper for compositing operations."""

    def __init__(self):
        pass

    def get_info(self) -> Dict[str, str]:
        return {"status": "ok", "module": "compositing"}

    async def apply_blend_mode(
        self,
        clip_id: str,
        blend_mode: Union[str, BlendMode],
        opacity: Optional[float] = None,
        db: Optional[AsyncSession] = None,
    ) -> ClipCompositing:
        return await apply_blend_mode(clip_id, blend_mode, opacity, db)

    async def set_clip_opacity(
        self,
        clip_id: str,
        opacity: float,
        db: AsyncSession,
    ) -> ClipCompositing:
        return await set_clip_opacity(clip_id, opacity, db)

    async def apply_picture_in_picture(
        self,
        timeline_id: Union[str, UUID],
        main_clip_id: str,
        overlay_clip_id: str,
        position: Any,
        size: Any,
        db: AsyncSession,
    ) -> Dict[str, Any]:
        return await apply_picture_in_picture(
            timeline_id, main_clip_id, overlay_clip_id, position, size, db
        )

    async def apply_chroma_key(
        self,
        clip_id: str,
        color: str,
        similarity: float = 0.3,
        blend: float = 0.1,
        db: Optional[AsyncSession] = None,
    ) -> ClipCompositing:
        return await apply_chroma_key(clip_id, color, similarity, blend, db)

    async def get_clip_compositing(
        self,
        clip_id: str,
        db: AsyncSession,
    ) -> Dict[str, Any]:
        return await get_clip_compositing(clip_id, db)

