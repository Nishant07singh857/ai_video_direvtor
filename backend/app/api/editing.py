from typing import Dict, Any, List, Literal, Optional
from pathlib import Path
import uuid

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func
from sqlalchemy import select, update

from app.core.database import get_db
from app.core.timeline import normalize_timeline
from app.models.editing import EditOperation, EditOperationType
from app.models.phase4 import Timeline
from app.models.project import Project
from app.models.rendering import RenderCache
from app.models.user import User
from app.models.media import MediaAsset
from app.api.projects import get_current_user, get_project

from fastapi import APIRouter, Depends, HTTPException, status
router = APIRouter()

import copy

def apply_edit_to_timeline(
    timeline_json: dict, 
    operation_type: EditOperationType, 
    parameters: dict, 
    target_item_id: str
) -> dict:
    updated_json = normalize_timeline(timeline_json)
    
    for track in updated_json["tracks"]:
        if "clips" not in track:
            continue
            
        clips = track["clips"]
        for i, clip in enumerate(clips):
            if clip.get("id") == target_item_id:
                if operation_type == EditOperationType.TRIM:
                    # Update source_start and source_end
                    if "trim_start" in parameters:
                        clip["source_start"] = parameters["trim_start"]
                    elif "source_start" in parameters:
                        clip["source_start"] = parameters["source_start"]
                        
                    if "trim_end" in parameters:
                        clip["source_end"] = parameters["trim_end"]
                    elif "source_end" in parameters:
                        clip["source_end"] = parameters["source_end"]
                        
                    clip["source_duration"] = clip["source_end"] - clip["source_start"]
                    clip["timeline_duration"] = clip["source_duration"]
                    clip["timeline_end"] = clip["timeline_start"] + clip["timeline_duration"]
                    
                elif operation_type == EditOperationType.SPLIT:
                    split_time = parameters.get("split_time")
                    if split_time is not None:
                        duration1 = split_time - clip["timeline_start"]
                        
                        clip1 = copy.deepcopy(clip)
                        clip1["id"] = f"{clip['id']}_1"
                        clip1["source_end"] = clip1["source_start"] + duration1
                        clip1["source_duration"] = duration1
                        clip1["timeline_end"] = split_time
                        clip1["timeline_duration"] = duration1
                        
                        clip2 = copy.deepcopy(clip)
                        clip2["id"] = f"{clip['id']}_2"
                        clip2["source_start"] = clip1["source_end"]
                        clip2["source_duration"] = clip["source_end"] - clip2["source_start"]
                        clip2["timeline_start"] = split_time
                        clip2["timeline_duration"] = clip2["source_duration"]
                        
                        track["clips"] = clips[:i] + [clip1, clip2] + clips[i+1:]
                        
                elif operation_type == EditOperationType.DELETE:
                    deleted_duration = clip["timeline_duration"]
                    track["clips"].pop(i)
                    # Shift subsequent clips backward
                    for j in range(i, len(track["clips"])):
                        track["clips"][j]["timeline_start"] -= deleted_duration
                        track["clips"][j]["timeline_end"] -= deleted_duration
                        
                elif operation_type == EditOperationType.MOVE:
                    new_start = parameters.get("new_start_time", parameters.get("timeline_start"))
                    if new_start is not None:
                        duration = clip["timeline_duration"]
                        clip["timeline_start"] = new_start
                        clip["timeline_end"] = new_start + duration
                        
                updated_json["total_duration"] = max(
                    [
                        clip.get("timeline_end", 0.0)
                        for current_track in updated_json.get("tracks", [])
                        for clip in current_track.get("clips", [])
                    ]
                    + [0.0]
                )
                updated_json["duration"] = updated_json["total_duration"]
                return updated_json

    updated_json["total_duration"] = max(
        [
            clip.get("timeline_end", 0.0)
            for current_track in updated_json.get("tracks", [])
            for clip in current_track.get("clips", [])
        ]
        + [0.0]
    )
    updated_json["duration"] = updated_json["total_duration"]
    return updated_json

async def _record_undo_snapshot(db, *, project_id, timeline_id, operation_type,
                                target_item_id, before_snapshot, parameters=None):
    """Enter an edit into the undo system with its pre-edit snapshot.

    Undo scope (Gap 1): /edits operations (trim/split/delete/move/add and
    JSON patch), advanced trim, clip PATCH and timeline PATCH all record a
    snapshot here, so POST .../undo can restore any of them. An edit row
    without a snapshot (legacy) makes undo fail visibly with 409 instead of
    silently succeeding.
    """
    result = await db.execute(
        select(func.max(EditOperation.sequence_order)).where(
            EditOperation.timeline_id == timeline_id)
    )
    max_seq = result.scalar() or 0
    edit_op = EditOperation(
        project_id=project_id,
        timeline_id=timeline_id,
        target_item_id=target_item_id,
        operation_type=operation_type,
        parameters={**(parameters or {}), "__before_timeline": copy.deepcopy(before_snapshot)},
        sequence_order=max_seq + 1,
    )
    db.add(edit_op)
    return edit_op


async def get_timeline(
    timeline_id: uuid.UUID,
    project: Project = Depends(get_project),
    db: AsyncSession = Depends(get_db),
) -> Timeline:
    result = await db.execute(
        select(Timeline).where(
            Timeline.id == timeline_id,
            Timeline.project_id == project.id,
        )
    )
    timeline = result.scalar_one_or_none()
    if not timeline:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Timeline not found",
        )
    return timeline

@router.get("/projects/{project_id}/timelines")
async def list_timelines(
    project_id: uuid.UUID,
    project: Project = Depends(get_project),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Timeline)
        .where(Timeline.project_id == project.id)
        .order_by(Timeline.created_at.desc())
    )
    timelines = result.scalars().all()
    return timelines

@router.get("/projects/{project_id}/timelines/{timeline_id}")
async def get_timeline_endpoint(
    project_id: uuid.UUID,
    timeline_id: uuid.UUID,
    timeline: Timeline = Depends(get_timeline),
):
    return timeline

@router.patch("/projects/{project_id}/timelines/{timeline_id}")
async def update_timeline(
    project_id: uuid.UUID,
    timeline_id: uuid.UUID,
    data: Dict[str, Any],
    project: Project = Depends(get_project),
    timeline: Timeline = Depends(get_timeline),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update a canonical timeline with optimistic concurrency protection.

    ``expected_version`` is transport metadata, not timeline content.  A
    stale editor receives 409 rather than silently overwriting a newer AI or
    human edit.
    """
    raw_expected_version = data.pop("expected_version", None)
    if raw_expected_version is not None:
        try:
            expected_version = int(raw_expected_version)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="expected_version must be an integer") from exc
        if expected_version != timeline.version_number:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Timeline changed since it was loaded. Refresh before saving.",
            )

    before_snapshot = copy.deepcopy(timeline.timeline_json or {})
    current_json = dict(timeline.timeline_json or {})
    current_json.update(data)
    canonical_json = normalize_timeline(current_json)
    next_version = timeline.version_number + 1
    try:
        result = await db.execute(
            update(Timeline)
            .where(
                Timeline.id == timeline.id,
                Timeline.version_number == timeline.version_number,
            )
            .values(
                timeline_json=canonical_json,
                total_duration=float(canonical_json.get("total_duration", 0.0)),
                version_number=next_version,
            )
        )
        if result.rowcount != 1:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Timeline changed since it was loaded. Refresh before saving.",
            )
        await db.execute(
            update(RenderCache)
            .where(RenderCache.timeline_id == timeline.id)
            .values(is_valid=False)
        )
        await _record_undo_snapshot(
            db, project_id=project.id, timeline_id=timeline.id,
            operation_type=EditOperationType.MOVE, target_item_id=None,
            before_snapshot=before_snapshot, parameters={"kind": "timeline_patch"},
        )
        await db.commit()
        timeline = await db.get(Timeline, timeline.id)
        if timeline is None:
            raise HTTPException(status_code=404, detail="Timeline not found after update")
        await db.refresh(timeline)
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    return timeline


from pydantic import BaseModel, Field


class AdvancedTrimRequest(BaseModel):
    mode: Literal["ripple_trim", "roll_edit", "slip_clip", "slide_clip"]
    clip_id: str
    delta_seconds: float = Field(..., ge=-3600.0, le=3600.0)
    edge: Literal["start", "end"] = "end"


def apply_advanced_trim(
    timeline_json: dict,
    *,
    mode: str,
    clip_id: str,
    delta_seconds: float,
    edge: str = "end",
) -> dict:
    """Apply Ripple, Roll, Slip, or Slide trim to canonical timeline tracks."""
    updated = normalize_timeline(timeline_json)
    delta = float(delta_seconds)
    min_dur = 0.1

    for track in updated.get("tracks", []):
        clips = sorted(track.get("clips") or [], key=lambda c: c.get("timeline_start", 0.0))
        idx = next((i for i, c in enumerate(clips) if c.get("id") == clip_id), None)
        if idx is None:
            continue

        clip = clips[idx]
        tl_start = float(clip.get("timeline_start", 0.0))
        tl_dur = float(clip.get("timeline_duration", 0.0))
        src_start = float(clip.get("source_start", 0.0))
        src_end = float(clip.get("source_end", src_start + tl_dur))

        if mode == "ripple_trim":
            if edge == "end":
                new_dur = max(min_dur, tl_dur + delta)
                applied = new_dur - tl_dur
                clip["timeline_duration"] = new_dur
                clip["timeline_end"] = tl_start + new_dur
                clip["source_end"] = max(src_start + min_dur, src_end + applied)
                clip["source_duration"] = clip["source_end"] - src_start
            else:
                new_dur = max(min_dur, tl_dur - delta)
                applied = tl_dur - new_dur
                clip["source_start"] = max(0.0, src_start + applied)
                clip["timeline_duration"] = new_dur
                clip["timeline_end"] = tl_start + new_dur
                clip["source_duration"] = clip["source_end"] - clip["source_start"]
                applied = new_dur - tl_dur

            for later in clips[idx + 1:]:
                later["timeline_start"] = max(0.0, float(later["timeline_start"]) + applied)
                later["timeline_end"] = later["timeline_start"] + float(later["timeline_duration"])

        elif mode == "roll_edit":
            if idx + 1 >= len(clips):
                raise HTTPException(status_code=400, detail="Roll edit requires a following clip on the track")
            nxt = clips[idx + 1]
            nxt_dur = float(nxt.get("timeline_duration", 0.0))
            max_grow = nxt_dur - min_dur
            max_shrink = -(tl_dur - min_dur)
            applied = max(max_shrink, min(max_grow, delta))

            clip["timeline_duration"] = tl_dur + applied
            clip["timeline_end"] = tl_start + clip["timeline_duration"]
            clip["source_end"] = max(src_start + min_dur, src_end + applied)

            nxt["timeline_start"] = clip["timeline_end"]
            nxt["timeline_duration"] = nxt_dur - applied
            nxt["timeline_end"] = nxt["timeline_start"] + nxt["timeline_duration"]
            nxt["source_start"] = max(0.0, float(nxt.get("source_start", 0.0)) + applied)

        elif mode == "slip_clip":
            shift = max(-src_start, delta)
            clip["source_start"] = round(src_start + shift, 4)
            clip["source_end"] = round(src_end + shift, 4)
            clip["source_duration"] = clip["source_end"] - clip["source_start"]

        elif mode == "slide_clip":
            min_start = float(clips[idx - 1]["timeline_end"]) if idx > 0 else 0.0
            new_start = max(0.0, tl_start + delta)
            if idx > 0 and new_start < min_start:
                delta_prev = min_start - new_start
                prev = clips[idx - 1]
                prev_new_dur = max(min_dur, float(prev["timeline_duration"]) - delta_prev)
                prev["timeline_duration"] = prev_new_dur
                prev["timeline_end"] = float(prev["timeline_start"]) + prev_new_dur
                new_start = prev["timeline_end"]
            clip["timeline_start"] = new_start
            clip["timeline_end"] = new_start + tl_dur
            if idx + 1 < len(clips):
                nxt = clips[idx + 1]
                if clip["timeline_end"] > float(nxt["timeline_start"]):
                    overlap = clip["timeline_end"] - float(nxt["timeline_start"])
                    nxt["timeline_start"] = clip["timeline_end"]
                    nxt["timeline_duration"] = max(min_dur, float(nxt["timeline_duration"]) - overlap)
                    nxt["timeline_end"] = nxt["timeline_start"] + nxt["timeline_duration"]

        track["clips"] = clips
        break
    else:
        raise HTTPException(status_code=404, detail=f"Clip '{clip_id}' not found on timeline")

    total = max(
        [c.get("timeline_end", 0.0) for t in updated.get("tracks", []) for c in t.get("clips", [])]
        + [0.0]
    )
    updated["total_duration"] = total
    updated["duration"] = total
    return updated


@router.post("/projects/{project_id}/timelines/{timeline_id}/trim-advanced")
async def advanced_trim_endpoint(
    project_id: uuid.UUID,
    timeline_id: uuid.UUID,
    body: AdvancedTrimRequest,
    project: Project = Depends(get_project),
    timeline: Timeline = Depends(get_timeline),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    before_snapshot = copy.deepcopy(timeline.timeline_json or {})
    updated_json = apply_advanced_trim(
        timeline.timeline_json,
        mode=body.mode,
        clip_id=body.clip_id,
        delta_seconds=body.delta_seconds,
        edge=body.edge,
    )
    timeline.timeline_json = updated_json
    timeline.total_duration = float(updated_json.get("total_duration", 0.0))
    timeline.version_number += 1
    await db.execute(
        update(RenderCache).where(RenderCache.timeline_id == timeline.id).values(is_valid=False)
    )
    await _record_undo_snapshot(
        db, project_id=project.id, timeline_id=timeline.id,
        operation_type=EditOperationType.TRIM, target_item_id=body.clip_id,
        before_snapshot=before_snapshot,
        parameters={"kind": "trim_advanced", "mode": body.mode,
                    "delta_seconds": body.delta_seconds, "edge": body.edge},
    )
    await db.commit()
    await db.refresh(timeline)
    return timeline


class TimelineCreate(BaseModel):
    name: str = "Timeline"
    resolution_width: int = 1920
    resolution_height: int = 1080
    fps: float = 30.0

@router.post("/projects/{project_id}/timelines", status_code=status.HTTP_201_CREATED)
async def create_timeline(
    project_id: uuid.UUID,
    data: TimelineCreate,
    project: Project = Depends(get_project),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    timeline = Timeline(
        project_id=project_id,
        version_number=1,
        timeline_json={
            "name": data.name,
            "resolution_width": data.resolution_width,
            "resolution_height": data.resolution_height,
            "fps": data.fps,
            "tracks": []
        },
        total_duration=0.0,
    )
    db.add(timeline)
    try:
        await db.commit()
        await db.refresh(timeline)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    return timeline


class AddClipPayload(BaseModel):
    media_id: uuid.UUID
    track_id: Optional[str] = None
    timeline_start: Optional[float] = None
    source_start: Optional[float] = 0.0
    duration: Optional[float] = None


@router.post("/timelines/{timeline_id}/clips", status_code=status.HTTP_201_CREATED)
@router.post("/projects/{project_id}/timelines/{timeline_id}/clips", status_code=status.HTTP_201_CREATED)
async def add_clip_to_timeline(
    timeline_id: uuid.UUID,
    data: AddClipPayload,
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Add a clip from a media asset to a timeline."""
    query = (
        select(Timeline)
        .join(Project, Project.id == Timeline.project_id)
        .where(Timeline.id == timeline_id, Project.user_id == current_user.id)
    )
    if project_id:
        query = query.where(Timeline.project_id == project_id)
    result = await db.execute(query)
    timeline = result.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    media_query = (
        select(MediaAsset)
        .join(Project, Project.id == MediaAsset.project_id)
        .where(MediaAsset.id == data.media_id, Project.user_id == current_user.id)
    )
    media_res = await db.execute(media_query)
    media = media_res.scalar_one_or_none()
    if not media:
        raise HTTPException(status_code=404, detail="Media asset not found")

    timeline_dict = dict(timeline.timeline_json or {})
    tracks = list(timeline_dict.get("tracks", []))

    media_type = media.media_type.value if hasattr(media.media_type, "value") else str(media.media_type)
    target_track_type = "audio" if media_type == "audio" else "video"

    target_track = None
    if data.track_id:
        for t in tracks:
            if t.get("id") == data.track_id:
                target_track = t
                break

    if target_track is None:
        for t in tracks:
            if t.get("type") == target_track_type:
                target_track = t
                break

    if target_track is None:
        target_track = {
            "id": f"{target_track_type}-{len(tracks) + 1}",
            "type": target_track_type,
            "track_index": len(tracks),
            "clips": [],
        }
        tracks.append(target_track)

    existing_clips = list(target_track.get("clips", []))
    clip_duration = float(data.duration or media.duration or 5.0)
    if data.timeline_start is not None:
        start_time = float(data.timeline_start)
    else:
        start_time = max([float(c.get("timeline_end", 0.0)) for c in existing_clips] + [0.0])

    clip_type = str(target_track.get("type") or target_track_type)
    new_clip = {
        "id": f"clip-{uuid.uuid4().hex[:8]}",
        "name": media.original_filename,
        "type": clip_type,
        "source": {
            "storage_key": media.storage_key,
            "media_asset_id": str(media.id),
        },
        "source_start": float(data.source_start or 0.0),
        "source_end": float((data.source_start or 0.0) + clip_duration),
        "source_duration": float(clip_duration),
        "timeline_start": float(start_time),
        "timeline_duration": float(clip_duration),
        "timeline_end": float(start_time + clip_duration),
        "sequence_order": len(existing_clips),
    }

    existing_clips.append(new_clip)
    target_track["clips"] = existing_clips
    timeline_dict["tracks"] = tracks

    canonical_json = normalize_timeline(timeline_dict)
    timeline.timeline_json = canonical_json
    timeline.total_duration = float(canonical_json.get("total_duration", 0.0))
    timeline.version_number += 1

    await db.commit()
    await db.refresh(timeline)
    return {"clip": new_clip, "timeline": timeline}


@router.patch("/timelines/{timeline_id}/clips/{clip_id}")
@router.patch("/projects/{project_id}/timelines/{timeline_id}/clips/{clip_id}")
async def patch_timeline_clip(
    timeline_id: uuid.UUID,
    clip_id: str,
    payload: Dict[str, Any],
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update clip properties such as volume."""
    query = (
        select(Timeline)
        .join(Project, Project.id == Timeline.project_id)
        .where(Timeline.id == timeline_id, Project.user_id == current_user.id)
    )
    if project_id:
        query = query.where(Timeline.project_id == project_id)
    result = await db.execute(query)
    timeline = result.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    before_snapshot = copy.deepcopy(timeline.timeline_json or {})
    timeline_dict = copy.deepcopy(dict(timeline.timeline_json or {}))
    tracks = list(timeline_dict.get("tracks", []))

    found_clip = None
    for track in tracks:
        for clip in track.get("clips", []):
            if str(clip.get("id")) == str(clip_id):
                found_clip = clip
                for k, v in payload.items():
                    clip[k] = v
                break
        if found_clip:
            break

    if not found_clip:
        raise HTTPException(status_code=404, detail=f"Clip with id '{clip_id}' not found")

    from sqlalchemy.orm.attributes import flag_modified
    # Canonicalise so e.g. a top-level volume patch lands in properties,
    # where the render compiler reads it.
    timeline_dict = normalize_timeline(timeline_dict)
    for track in timeline_dict.get("tracks", []):
        for clip in track.get("clips", []):
            if str(clip.get("id")) == str(clip_id):
                found_clip = clip
    timeline.timeline_json = timeline_dict
    timeline.total_duration = float(timeline_dict.get("total_duration", 0.0))
    timeline.version_number += 1
    flag_modified(timeline, "timeline_json")
    await _record_undo_snapshot(
        db, project_id=timeline.project_id, timeline_id=timeline.id,
        operation_type=EditOperationType.MOVE, target_item_id=str(clip_id),
        before_snapshot=before_snapshot, parameters={"kind": "clip_patch"},
    )

    await db.commit()
    await db.refresh(timeline)
    return {"status": "success", "clip": found_clip, "timeline": timeline.timeline_json}


class ApplyEditRequest(BaseModel):
    operation_type: EditOperationType = EditOperationType.MOVE
    parameters: Dict[str, Any] = Field(default_factory=dict)
    target_item_id: Optional[str] = None
    json_patch: Optional[List[Dict[str, Any]]] = None
    operations: Optional[List[Dict[str, Any]]] = None


@router.post("/projects/{project_id}/timelines/{timeline_id}/edits")
async def apply_edit_operation(
    project_id: uuid.UUID,
    timeline_id: uuid.UUID,
    body: ApplyEditRequest,
    project: Project = Depends(get_project),
    timeline: Timeline = Depends(get_timeline),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Apply an edit operation (TRIM, SPLIT, DELETE, MOVE, ADD) or RFC 6902 JSON patch to a timeline.
    """
    from app.services.nlp_editor import apply_rfc6902_patch

    result = await db.execute(
        select(func.max(EditOperation.sequence_order)).where(
            EditOperation.timeline_id == timeline_id
        )
    )
    max_seq = result.scalar() or 0

    before_snapshot = copy.deepcopy(timeline.timeline_json or {})

    patch_ops = body.json_patch or (
        body.parameters.get("json_patch") if isinstance(body.parameters, dict) else None
    )

    # Multi-operation contract: ``operations`` + ``json_patch`` from the
    # NL preview describe the SAME edits, so a non-empty patch is the
    # complete application (applying both would double-apply).  With no
    # patch, every operation is applied sequentially — previously only
    # the first operation ran and the rest were silently dropped.
    operations = body.operations or (
        body.parameters.get("operations")
        if isinstance(body.parameters, dict) else None
    ) or []
    applied_count = 0
    if patch_ops:
        updated_json = apply_rfc6902_patch(timeline.timeline_json or {}, patch_ops)
        updated_json = normalize_timeline(updated_json)
        timeline.timeline_json = updated_json
        timeline.total_duration = float(updated_json.get("total_duration", 0.0))
        applied_count = len(operations) or len(patch_ops)
    elif operations:
        updated_json = timeline.timeline_json or {}
        for op in operations:
            if not isinstance(op, dict):
                raise HTTPException(status_code=422, detail="Each operation must be an object")
            target = op.get("target_item_id")
            if not target:
                raise HTTPException(
                    status_code=422,
                    detail="Every operation needs target_item_id (or send json_patch)")
            clip_ids = {
                str(c.get("id"))
                for t in (updated_json.get("tracks") or [])
                for c in (t.get("clips") or [])
            }
            if str(target) not in clip_ids:
                raise HTTPException(
                    status_code=422,
                    detail=f"Operation target clip '{target}' not on timeline; nothing applied")
            try:
                op_type = EditOperationType(
                    str(op.get("operation_type") or op.get("type") or "move").lower())
            except ValueError:
                raise HTTPException(
                    status_code=422,
                    detail=f"Unknown operation_type '{op.get('operation_type')}'")
            updated_json = apply_edit_to_timeline(
                updated_json, op_type, op.get("parameters") or {}, str(target))
            applied_count += 1
        timeline.timeline_json = updated_json
        timeline.total_duration = float(updated_json.get("total_duration", 0.0))
    else:
        if not body.target_item_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="target_item_id, operations, or non-empty json_patch is required",
            )
        updated_json = apply_edit_to_timeline(
            timeline.timeline_json or {},
            body.operation_type,
            body.parameters,
            body.target_item_id,
        )
        timeline.timeline_json = updated_json
        timeline.total_duration = float(updated_json.get("total_duration", 0.0))
        applied_count = 1

    edit_op = EditOperation(
        project_id=project_id,
        timeline_id=timeline_id,
        target_item_id=body.target_item_id,
        operation_type=body.operation_type,
        parameters={
            **(body.parameters if isinstance(body.parameters, dict) else {}),
            **({"json_patch": patch_ops} if patch_ops else {}),
            "__before_timeline": before_snapshot,
        },
        sequence_order=max_seq + 1,
    )
    db.add(edit_op)

    timeline.version_number += 1
    await db.execute(
        update(RenderCache)
        .where(RenderCache.timeline_id == timeline.id)
        .values(is_valid=False)
    )

    try:
        await db.commit()
        await db.refresh(edit_op)
        await db.refresh(timeline)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(e))

    return {
        "id": edit_op.id,
        "operation_type": edit_op.operation_type,
        "parameters": edit_op.parameters,
        "sequence_order": edit_op.sequence_order,
        "target_item_id": edit_op.target_item_id,
        "version_number": timeline.version_number,
        "applied_count": applied_count,
        "timeline": timeline.timeline_json,
    }

@router.get("/projects/{project_id}/timelines/{timeline_id}/edits")
async def list_edit_operations(
    project_id: uuid.UUID,
    timeline_id: uuid.UUID,
    project: Project = Depends(get_project),
    timeline: Timeline = Depends(get_timeline),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List all edit operations for a timeline."""
    result = await db.execute(
        select(EditOperation)
        .where(EditOperation.timeline_id == timeline_id)
        .order_by(EditOperation.sequence_order.asc())
    )
    edits = result.scalars().all()
    
    return {
        "edits": [
            {
                "id": edit.id,
                "operation_type": edit.operation_type,
                "parameters": edit.parameters,
                "sequence_order": edit.sequence_order,
                "target_item_id": edit.target_item_id,
                "is_undone": edit.is_undone,
            }
            for edit in edits
        ]
    }

@router.post("/projects/{project_id}/timelines/{timeline_id}/undo")
async def undo_last_edit(
    project_id: uuid.UUID,
    timeline_id: uuid.UUID,
    project: Project = Depends(get_project),
    timeline: Timeline = Depends(get_timeline),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Undo the last edit operation."""
    # Find last applied operation
    result = await db.execute(
        select(EditOperation)
        .where(
            EditOperation.timeline_id == timeline_id,
            EditOperation.is_undone == False
        )
        .order_by(EditOperation.sequence_order.desc())
        .limit(1)
    )
    last_edit = result.scalar_one_or_none()
    
    if not last_edit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No edit operations to undo",
        )
        
    params = dict(last_edit.parameters or {})
    if not isinstance(params.get("__before_timeline"), dict):
        # Never silent-success: without a snapshot this edit cannot be
        # undone. Leave it un-undone and the timeline untouched.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"Edit operation {last_edit.id} has no undo snapshot "
                    "and cannot be undone"),
        )
    restored_json = copy.deepcopy(params["__before_timeline"])
    timeline.timeline_json = restored_json
    timeline.total_duration = float(restored_json.get("total_duration", 0.0))
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(timeline, "timeline_json")

    last_edit.is_undone = True
    timeline.version_number += 1

    await db.execute(
        update(RenderCache)
        .where(RenderCache.timeline_id == timeline.id)
        .values(is_valid=False)
    )

    try:
        await db.commit()
        await db.refresh(timeline)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    return {
        "status": "success",
        "undone_operation_id": last_edit.id,
        "version_number": timeline.version_number,
        "timeline": timeline.timeline_json,
    }


from app.services.nlp_editor import get_nlp_editor_service
from app.services.transcript_editor import get_transcript_editor_service


class NLCommandRequest(BaseModel):
    command: str
    timeline: Optional[Dict[str, Any]] = None
    timeline_id: Optional[uuid.UUID] = None
    project_id: Optional[uuid.UUID] = None
    apply: bool = False


class TranscriptCutRequest(BaseModel):
    start_time: float = 0.0
    end_time: float = 0.0
    deleted_text: Optional[str] = None
    transcript_words: Optional[List[Dict[str, Any]]] = None
    start_word_index: Optional[int] = None
    end_word_index: Optional[int] = None
    timeline: Optional[Dict[str, Any]] = None
    timeline_id: Optional[uuid.UUID] = None
    project_id: Optional[uuid.UUID] = None


@router.post("/editing/nl-command")
@router.post("/nl-command")
async def execute_nl_command(
    request: NLCommandRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Phase 8: Natural Language Video Editing endpoint.

    Translates natural language instructions into RFC 6902 JSON Patch operations
    and structured EDL edits. When ``apply=False`` (default), returns a preview
    diff for explicit user confirmation via ``/edits``.
    """
    target_timeline = request.timeline
    timeline_record = None

    if request.timeline_id:
        result = await db.execute(
            select(Timeline).where(Timeline.id == request.timeline_id)
        )
        timeline_record = result.scalar_one_or_none()
        if not timeline_record:
            raise HTTPException(status_code=404, detail="Timeline not found")
        proj_res = await db.execute(
            select(Project).where(
                Project.id == timeline_record.project_id,
                Project.user_id == current_user.id,
            )
        )
        if not proj_res.scalar_one_or_none():
            raise HTTPException(status_code=403, detail="Not authorized to access this timeline")
        if not target_timeline:
            target_timeline = timeline_record.timeline_json
    elif request.project_id:
        proj_res = await db.execute(
            select(Project).where(
                Project.id == request.project_id,
                Project.user_id == current_user.id,
            )
        )
        if not proj_res.scalar_one_or_none():
            raise HTTPException(status_code=403, detail="Not authorized to access this project")

    if not target_timeline:
        raise HTTPException(
            status_code=400,
            detail="Either timeline JSON or timeline_id must be provided"
        )

    service = get_nlp_editor_service()
    edit_result = await service.process_command(request.command, target_timeline)

    applied = False
    has_changes = bool(edit_result.operations or edit_result.json_patch)
    if timeline_record and request.apply and has_changes:
        timeline_record.timeline_json = edit_result.modified_timeline
        timeline_record.total_duration = float(edit_result.modified_timeline.get("total_duration", 0.0))
        timeline_record.version_number += 1
        await db.execute(
            update(RenderCache)
            .where(RenderCache.timeline_id == timeline_record.id)
            .values(is_valid=False)
        )
        try:
            await db.commit()
            await db.refresh(timeline_record)
            applied = True
        except Exception as exc:
            await db.rollback()
            raise HTTPException(status_code=500, detail=f"Database update failed: {exc}")

    return {
        "command": edit_result.command,
        "intent": edit_result.intent.model_dump(),
        "operations": [op.model_dump() for op in edit_result.operations],
        "json_patch": edit_result.json_patch,
        "modified_timeline": edit_result.modified_timeline,
        "message": edit_result.message,
        "applied": applied,
    }


@router.post("/editing/transcript-cut")
@router.post("/transcript-cut")
async def execute_transcript_cut(
    request: TranscriptCutRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Phase 9: Transcript-Based Video Editing endpoint.

    Cuts selected word/sentence ranges from the transcript and ripples
    the timeline JSON to eliminate the corresponding video segment.
    """
    target_timeline = request.timeline
    timeline_record = None

    if request.timeline_id:
        result = await db.execute(
            select(Timeline).where(Timeline.id == request.timeline_id)
        )
        timeline_record = result.scalar_one_or_none()
        if not timeline_record:
            raise HTTPException(status_code=404, detail="Timeline not found")
        proj_res = await db.execute(
            select(Project).where(
                Project.id == timeline_record.project_id,
                Project.user_id == current_user.id,
            )
        )
        if not proj_res.scalar_one_or_none():
            raise HTTPException(status_code=403, detail="Not authorized to access this timeline")
        if not target_timeline:
            target_timeline = timeline_record.timeline_json

    if not target_timeline:
        raise HTTPException(
            status_code=400,
            detail="Either timeline JSON or timeline_id must be provided"
        )

    service = get_transcript_editor_service()
    if request.transcript_words and request.start_word_index is not None:
        cut_result = service.cut_words_or_text(
            target_timeline,
            request.transcript_words,
            request.start_word_index,
            request.end_word_index or request.start_word_index,
        )
    else:
        cut_result = service.cut_range(
            target_timeline,
            request.start_time,
            request.end_time,
            deleted_text=request.deleted_text,
        )

    if timeline_record:
        timeline_record.timeline_json = cut_result.modified_timeline
        timeline_record.total_duration = float(cut_result.modified_timeline.get("total_duration", 0.0))
        timeline_record.version_number += 1
        await db.execute(
            update(RenderCache)
            .where(RenderCache.timeline_id == timeline_record.id)
            .values(is_valid=False)
        )
        try:
            await db.commit()
            await db.refresh(timeline_record)
        except Exception as exc:
            await db.rollback()
            raise HTTPException(status_code=500, detail=f"Database update failed: {exc}")

    return {
        "cut_start": cut_result.cut_start,
        "cut_end": cut_result.cut_end,
        "cut_duration": cut_result.cut_duration,
        "deleted_text": cut_result.deleted_text,
        "operations": [op.model_dump() for op in cut_result.operations],
        "modified_timeline": cut_result.modified_timeline,
        "message": cut_result.message,
    }

