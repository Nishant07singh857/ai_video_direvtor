from typing import List, Dict, Any, Optional, Tuple
from uuid import UUID, uuid4
import os
import re
import math
import copy
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import MediaAsset, Project, Timeline, User
from app.services.media_resolver import resolve_media_path
from app.services.storage import get_storage_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Audio Engine"])

AUDIO_ENGINE_DEFAULTS = {
    "ducking_target_volume": 0.15,
    "ducking_attack_time": 0.2,
    "ducking_release_time": 0.5,
    "base_music_volume": 0.3,
}


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------

class AddMusicTrackRequest(BaseModel):
    timeline_id: UUID
    music_file_path: str
    volume: Optional[float] = Field(0.3, ge=0.0, le=2.0)
    fade_in: Optional[float] = Field(2.0, ge=0.0)
    fade_out: Optional[float] = Field(2.0, ge=0.0)


class AutoDuckRequest(BaseModel):
    timeline_id: UUID


class WaveformResponse(BaseModel):
    samples: List[float]
    duration: float
    sample_rate: int


# ---------------------------------------------------------------------------
# Existing Config Endpoint
# ---------------------------------------------------------------------------

@router.get("/config")
def get_config(current_user: User = Depends(get_current_user)):
    return dict(AUDIO_ENGINE_DEFAULTS)


# ---------------------------------------------------------------------------
# TASK 11A: Add Background Music Track
# ---------------------------------------------------------------------------

@router.post("/add-music-track")
async def add_music_track(
    payload: AddMusicTrackRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Adds a background music clip to the timeline's audio track in Timeline JSON.
    Returns the updated timeline.
    """
    result = await db.execute(
        select(Timeline)
        .join(Project, Project.id == Timeline.project_id)
        .where(Timeline.id == payload.timeline_id, Project.user_id == current_user.id)
    )
    timeline = result.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timeline not found")

    music_path = await resolve_media_path(
        db=db, current_user=current_user, file_path=payload.music_file_path
    )

    timeline_json = copy.deepcopy(dict(timeline.timeline_json or {}))
    tracks = list(timeline_json.get("tracks", []))

    # Look for existing music track or audio track dedicated to music
    music_track = None
    for track in tracks:
        track_name = str(track.get("name", "")).lower()
        if "music" in track_name or track.get("role") == "music":
            music_track = track
            break

    # If no music track exists, create a dedicated audio music track
    if music_track is None:
        music_track = {
            "id": f"track-music-{uuid4().hex[:8]}",
            "name": "Background Music",
            "type": "audio",
            "track_type": "audio",
            "role": "music",
            "track_index": len(tracks),
            "clips": [],
        }
        tracks.append(music_track)

    music_clips = list(music_track.get("clips", []))
    total_duration = float(timeline.total_duration or timeline_json.get("total_duration", 60.0))
    if total_duration <= 0:
        total_duration = 60.0

    clip_id = f"clip-music-{uuid4().hex[:8]}"
    new_music_clip = {
        "id": clip_id,
        "name": os.path.basename(music_path) or "Background Music",
        "media_path": music_path,
        "source_path": music_path,
        "clip_type": "music",
        "type": "music",
        "timeline_start": 0.0,
        "timeline_duration": total_duration,
        "timeline_end": total_duration,
        "source_start": 0.0,
        "source_duration": total_duration,
        "source_end": total_duration,
        "volume": float(payload.volume if payload.volume is not None else 0.3),
        "fade_in": float(payload.fade_in if payload.fade_in is not None else 2.0),
        "fade_out": float(payload.fade_out if payload.fade_out is not None else 2.0),
    }

    music_clips.append(new_music_clip)
    music_track["clips"] = music_clips
    timeline_json["tracks"] = tracks

    timeline.timeline_json = timeline_json
    timeline.version_number += 1
    flag_modified(timeline, "timeline_json")

    await db.commit()
    await db.refresh(timeline)
    return timeline.timeline_json


# ---------------------------------------------------------------------------
# TASK 11A: Auto-Duck Endpoint
# ---------------------------------------------------------------------------

def _split_music_clip_for_ducking(
    clip: Dict[str, Any],
    voice_intervals: List[Tuple[float, float]],
) -> List[Dict[str, Any]]:
    """
    Splits music clip at voice segment boundaries:
    - 0.15 volume during voice segments
    - 0.8 volume during non-voice segments
    """
    c_start = float(clip.get("timeline_start", 0.0))
    c_end = float(clip.get("timeline_end", c_start + clip.get("timeline_duration", 0.0)))
    if c_end <= c_start:
        return [clip]

    cut_points = {c_start, c_end}
    for v_start, v_end in voice_intervals:
        if c_start < v_start < c_end:
            cut_points.add(v_start)
        if c_start < v_end < c_end:
            cut_points.add(v_end)

    sorted_cuts = sorted(list(cut_points))
    res = []
    base_src_start = float(clip.get("source_start", 0.0))

    for i in range(len(sorted_cuts) - 1):
        seg_start = sorted_cuts[i]
        seg_end = sorted_cuts[i + 1]
        seg_dur = seg_end - seg_start
        if seg_dur <= 0.01:
            continue
        mid = (seg_start + seg_end) / 2.0
        is_voice = any(v_start <= mid <= v_end for v_start, v_end in voice_intervals)
        vol = 0.15 if is_voice else 0.8

        sub = copy.deepcopy(clip)
        sub["id"] = f"{clip.get('id', 'music')}-duck-{i+1}"
        sub["timeline_start"] = seg_start
        sub["timeline_end"] = seg_end
        sub["timeline_duration"] = seg_dur
        offset = seg_start - c_start
        sub["source_start"] = base_src_start + offset
        sub["source_end"] = base_src_start + offset + seg_dur
        sub["source_duration"] = seg_dur
        sub["volume"] = vol
        sub["is_ducked"] = is_voice
        res.append(sub)

    return res or [clip]


@router.post("/auto-duck")
async def auto_duck_timeline(
    payload: AutoDuckRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Scans timeline for voice and music clips. Sets music volume to 0.15 during voice
    segments and 0.8 during non-voice segments. Returns updated timeline.
    """
    result = await db.execute(
        select(Timeline)
        .join(Project, Project.id == Timeline.project_id)
        .where(Timeline.id == payload.timeline_id, Project.user_id == current_user.id)
    )
    timeline = result.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timeline not found")

    timeline_json = copy.deepcopy(dict(timeline.timeline_json or {}))
    tracks = list(timeline_json.get("tracks", []))

    # 1. Identify voice intervals across all dialogue and video tracks
    voice_intervals: List[Tuple[float, float]] = []
    for track in tracks:
        t_name = str(track.get("name", "")).lower()
        t_type = str(track.get("type", "")).lower()
        if "music" not in t_name and track.get("role") != "music":
            for clip in track.get("clips", []):
                c_type = str(clip.get("clip_type", clip.get("type", ""))).lower()
                if c_type in ["dialogue", "voice", "speech", "video"] or t_type in ["video", "dialogue"]:
                    v_start = float(clip.get("timeline_start", 0.0))
                    v_end = float(clip.get("timeline_end", v_start + clip.get("timeline_duration", 0.0)))
                    if v_end > v_start:
                        voice_intervals.append((v_start, v_end))

    # Merge overlapping voice intervals
    voice_intervals.sort(key=lambda x: x[0])
    merged_voice: List[Tuple[float, float]] = []
    for interval in voice_intervals:
        if not merged_voice:
            merged_voice.append(interval)
        else:
            prev_start, prev_end = merged_voice[-1]
            if interval[0] <= prev_end:
                merged_voice[-1] = (prev_start, max(prev_end, interval[1]))
            else:
                merged_voice.append(interval)

    # 2. Apply ducking to music clips
    for track in tracks:
        t_name = str(track.get("name", "")).lower()
        is_music_track = "music" in t_name or track.get("role") == "music"
        new_clips = []
        for clip in track.get("clips", []):
            c_type = str(clip.get("clip_type", clip.get("type", ""))).lower()
            if is_music_track or c_type == "music":
                if not merged_voice:
                    ducked_clip = copy.deepcopy(clip)
                    ducked_clip["volume"] = 0.8
                    new_clips.append(ducked_clip)
                else:
                    split_clips = _split_music_clip_for_ducking(clip, merged_voice)
                    new_clips.extend(split_clips)
            else:
                new_clips.append(clip)
        track["clips"] = new_clips

    timeline_json.setdefault("audio_settings", {})["ducking"] = True
    timeline_json["tracks"] = tracks

    timeline.timeline_json = timeline_json
    timeline.version_number += 1
    flag_modified(timeline, "timeline_json")

    await db.commit()
    await db.refresh(timeline)
    return timeline.timeline_json


# ---------------------------------------------------------------------------
# TASK 11A: Waveform Extraction via FFmpeg astats
# ---------------------------------------------------------------------------

@router.get("/waveform/{media_id}", response_model=WaveformResponse)
async def get_audio_waveform(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Extracts amplitude data using FFmpeg astats:
    ffmpeg -i input.mp4 -af astats=metadata=1:reset=1 -f null -
    Returns {"samples": [0.2, 0.8, 0.4, ...], "duration": 120.0, "sample_rate": 100}
    """
    result = await db.execute(
        select(MediaAsset)
        .join(Project, Project.id == MediaAsset.project_id)
        .where(MediaAsset.id == media_id, Project.user_id == current_user.id)
    )
    media = result.scalar_one_or_none()
    if not media:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found")

    storage = get_storage_service()
    file_path = storage.get_path(media.storage_key) if media.storage_key else None
    duration = float(media.duration or 0.0)
    if not file_path or not os.path.isfile(file_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media file not found on disk")

    samples: List[float] = []
    sample_rate = 100

    cmd = [
        "ffmpeg", "-y", "-i", file_path,
        "-af", "astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
        "-f", "null", "-"
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Waveform extraction failed: {stderr.decode('utf-8', errors='ignore')[-300:]}",
        )
    output = stdout.decode("utf-8", errors="ignore")

    for match in re.finditer(r"lavfi\.astats\.Overall\.RMS_level=(-?[\d\.]+|-inf)", output):
        val_str = match.group(1)
        if val_str == "-inf":
            samples.append(0.0)
        else:
            try:
                db_val = float(val_str)
                amp = max(0.02, min(1.0, (db_val + 60.0) / 60.0))
                samples.append(round(amp, 3))
            except ValueError:
                pass

    return WaveformResponse(
        samples=samples,
        duration=duration,
        sample_rate=sample_rate,
    )


# ---------------------------------------------------------------------------
# Clip Patch Endpoint (Volume / Properties)
# ---------------------------------------------------------------------------

@router.patch("/timelines/{timeline_id}/clips/{clip_id}")
async def patch_timeline_clip(
    timeline_id: UUID,
    clip_id: str,
    payload: Dict[str, Any],
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Updates properties (such as volume) for a specific clip on a timeline.
    """
    result = await db.execute(
        select(Timeline)
        .join(Project, Project.id == Timeline.project_id)
        .where(Timeline.id == timeline_id, Project.user_id == current_user.id)
    )
    timeline = result.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timeline not found")

    timeline_json = copy.deepcopy(dict(timeline.timeline_json or {}))
    tracks = list(timeline_json.get("tracks", []))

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
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Clip with id '{clip_id}' not found",
        )

    timeline.timeline_json = timeline_json
    timeline.version_number += 1
    flag_modified(timeline, "timeline_json")

    await db.commit()
    await db.refresh(timeline)
    return {"status": "success", "clip": found_clip, "timeline": timeline.timeline_json}
