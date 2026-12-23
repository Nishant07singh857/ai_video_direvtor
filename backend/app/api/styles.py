"""Styles API: authenticated style templates extracted from real detected cuts.

Clone honesty contract: the returned/persisted timeline and media slots are
derived from the reference video's probed duration and detected scene cuts.
No fixed-duration slots and no empty ``timeline: []`` success payload: if the
reference cannot be probed, the request fails visibly and nothing is saved.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiofiles
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.models.template import VideoTemplate
from app.services.smart_cut_service import SmartCutService
from app.services.template_library import BUILTIN_TEMPLATES

router = APIRouter()

# Reference-video upload guards: extension allowlist + streamed size cap.
# The old code did ``await reference_video.read()`` (whole upload into RAM,
# no size limit, any extension) -- a memory/disk exhaustion primitive.
ALLOWED_REFERENCE_EXTENSIONS = {
    ".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".mpeg", ".mpg",
    ".3gp", ".3g2", ".m4v",
}
# A style reference only needs cuts/duration; 512 MiB is generous and far
# below the general media MAX_UPLOAD_SIZE. Effective cap is the smaller.
MAX_REFERENCE_VIDEO_BYTES = 512 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 64 * 1024


async def _probe_duration_seconds(path: Path) -> Optional[float]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    proc = await asyncio.create_subprocess_exec(
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    if proc.returncode != 0:
        return None
    try:
        duration = float(json.loads(stdout.decode("utf-8"))["format"]["duration"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    return duration if duration > 0 else None


def build_timeline_from_cuts(
    duration: float, cuts: List[float], media_ids: List[str]
) -> Dict[str, Any]:
    """Build slots/clips from real cut boundaries; never invent durations."""
    boundaries = [0.0]
    for cut in sorted(cuts):
        if 0.0 < cut < duration and cut - boundaries[-1] > 0.05:
            boundaries.append(float(cut))
    boundaries.append(float(duration))

    slots: List[Dict[str, Any]] = []
    clips: List[Dict[str, Any]] = []
    for i, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        slot_duration = round(end - start, 3)
        media_id = media_ids[i] if i < len(media_ids) else None
        slots.append(
            {"slot_index": i, "duration": slot_duration, "media_asset_id": media_id}
        )
        clips.append(
            {
                "id": str(uuid.uuid4()),
                "type": "video",
                "source": {"media_asset_id": media_id, "storage_key": None},
                "source_start": 0.0,
                "source_end": slot_duration,
                "source_duration": slot_duration,
                "timeline_start": round(start, 3),
                "timeline_end": round(end, 3),
                "timeline_duration": slot_duration,
                "sequence_order": i,
                "properties": {},
            }
        )
    timeline = {
        "version": 1,
        "total_duration": round(float(duration), 3),
        "duration": round(float(duration), 3),
        "tracks": [{"id": "video-1", "type": "video", "track_index": 0, "clips": clips}],
        "beatmap": boundaries[1:-1],
    }
    return {"slots": slots, "timeline": timeline, "beatmap": boundaries[1:-1]}


@router.post("/clone")
async def clone_video_style(
    reference_video: UploadFile = File(...),
    user_media_ids: str = Form(""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Analyze uploaded reference video cuts and persist a reusable VideoTemplate."""
    safe_name = Path(reference_video.filename or "reference.mp4").name
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_REFERENCE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported reference video extension: {ext or '(none)'}",
        )
    content_type = (reference_video.content_type or "").split(";", 1)[0].strip()
    if content_type and content_type != "application/octet-stream" \
            and not content_type.startswith("video/"):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported reference video content type: {content_type}",
        )
    max_bytes = min(MAX_REFERENCE_VIDEO_BYTES, settings.MAX_UPLOAD_SIZE)
    # Server-generated temp name (validated extension only, never the
    # client filename) and streamed write with a hard size cap.
    tmp_path = Path(tempfile.gettempdir()) / f"style_ref_{uuid.uuid4().hex}{ext}"
    try:
        written = 0
        async with aiofiles.open(tmp_path, "wb") as out:
            while chunk := await reference_video.read(_UPLOAD_CHUNK_BYTES):
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Reference video too large. Maximum size: {max_bytes} bytes",
                    )
                await out.write(chunk)
        if written == 0:
            raise HTTPException(status_code=400, detail="Reference video is empty")

        duration = await _probe_duration_seconds(tmp_path)
        if duration is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "style_clone_unavailable: could not probe reference video "
                    "duration, so no timeline was generated"
                ),
            )
        cuts = await SmartCutService().detect_scene_changes(str(tmp_path))
        cut_times = [
            float(c.get("timestamp", c.get("time", 0.0)))
            for c in cuts
            if isinstance(c, dict)
        ] if isinstance(cuts, list) else []
    finally:
        tmp_path.unlink(missing_ok=True)

    media_ids = [mid.strip() for mid in user_media_ids.split(",") if mid.strip()]
    built = build_timeline_from_cuts(duration, cut_times, media_ids)
    template = VideoTemplate(
        id=uuid.uuid4(),
        name=f"Cloned: {Path(safe_name).stem}",
        description=f"Style extracted from detected cuts in {safe_name}",
        beatmap=built["beatmap"],
        media_slots=built["slots"],
        global_effects={"transitions": "crossfade", "source_filename": safe_name},
        is_public=False,
    )
    db.add(template)
    await db.commit()
    await db.refresh(template)

    return {
        "status": "success",
        "message": (
            f"Cloned style from {safe_name}: {len(built['slots'])} slot(s) "
            f"from {len(built['beatmap'])} detected cut(s)"
        ),
        "generated_template_id": str(template.id),
        "beatmap_cuts": len(built["beatmap"]),
        "duration_seconds": round(float(duration), 3),
        "media_slots": built["slots"],
        "timeline": built["timeline"],
    }


@router.get("/")
async def list_available_styles(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(VideoTemplate).order_by(VideoTemplate.created_at.desc()).limit(25)
        )
    ).scalars().all()
    styles_list: List[Dict[str, Any]] = [
        {"id": str(t.id), "name": t.name, "type": "cloned", "description": t.description}
        for t in rows
    ]
    for key, tpl in BUILTIN_TEMPLATES.items():
        styles_list.append(
            {
                "id": key,
                "name": tpl["name"],
                "type": "preset",
                "description": tpl.get("description"),
            }
        )
    return {"status": "success", "styles": styles_list}
