"""Sample/demo project seed: demo user + project + real clips + timeline.

A fresh install used to open on an empty editor.  This seed (explicit
command only -- ``python scripts/seed_demo_project.py`` -- never run at
startup) creates:

* a clearly-labelled demo user (``demo@ai-video-director.local``),
* a "Demo Project" with three short sample clips generated locally by
  FFmpeg (colour/test-pattern + tone, labelled demo media -- not stock
  footage pretending to be a user upload),
* a timeline with those clips (hook/development/climax), a title and a
  demo caption overlay, so the editor opens on something real.

Idempotent: re-running returns the existing demo project untouched
(``--force`` recreates it).  Local storage only; on S3 it refuses
honestly instead of writing files the storage layer cannot serve.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import get_password_hash_async
from app.core.timeline import TIMELINE_SCHEMA, normalize_timeline, validate_timeline
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline, TimelineStatus
from app.models.project import Project
from app.models.user import User
from app.services.storage import LocalStorageService, get_storage_service

DEMO_EMAIL = "demo@ai-video-director.local"
DEMO_PROJECT_NAME = "Demo Project — Sample Timeline"
# Demo-only default so the seeded account can be opened immediately;
# override with DEMO_USER_PASSWORD / --password.  Local demo account,
# never seeded automatically.
DEMO_DEFAULT_PASSWORD = "demo12345"

_CLIPS = [
    # (filename, ffmpeg video source, tone Hz, role, label)
    ("demo-clip-1-hook.mp4", "testsrc2=size=1280x720:rate=30", 440, "hook",
     "Demo clip 1 — hook"),
    ("demo-clip-2-development.mp4", "color=c=0x15803d:size=1280x720:rate=30",
     554, "development", "Demo clip 2 — development"),
    ("demo-clip-3-climax.mp4", "color=c=0xb45309:size=1280x720:rate=30",
     659, "climax", "Demo clip 3 — climax"),
]
_CLIP_SECONDS = 4.0


class DemoSeedError(RuntimeError):
    """Seed cannot run honestly in this environment (no FFmpeg / S3)."""


async def _generate_clip(ffmpeg: str, dest: Path, source: str, tone_hz: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi", "-i", source,
        "-f", "lavfi", "-i", f"sine=frequency={tone_hz}:sample_rate=48000",
        "-t", str(_CLIP_SECONDS),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
        "-c:a", "aac", "-shortest", str(dest),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    _, stderr = await proc.communicate()
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
        raise DemoSeedError(
            f"FFmpeg demo clip generation failed for {dest.name}: "
            f"{stderr.decode(errors='replace')[-400:]}")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def seed_demo_project(
    db: AsyncSession,
    *,
    email: str = DEMO_EMAIL,
    password: Optional[str] = None,
    force: bool = False,
) -> dict[str, Any]:
    """Create (or return) the demo user/project/timeline.  See module doc."""
    if settings.ENVIRONMENT.strip().lower() in {"staging", "production", "prod"} \
            and not (password or os.getenv("DEMO_USER_PASSWORD")):
        raise DemoSeedError(
            "demo seed in staging/production requires an explicit "
            "DEMO_USER_PASSWORD/--password; the built-in default is refused"
        )
    storage = get_storage_service()
    if not isinstance(storage, LocalStorageService):
        raise DemoSeedError(
            "demo seed local storage ke liye hai; STORAGE_PROVIDER=s3 par "
            "sample clips upload route se dalo, seed nahi chalega")
    ffmpeg = settings.FFMPEG_PATH or shutil.which("ffmpeg")
    if not ffmpeg:
        raise DemoSeedError(
            "ffmpeg nahi mila; demo clips generate nahi ho sakte "
            "(fake/empty assets seed nahi kiye jayenge)")

    user = (await db.execute(
        select(User).where(User.email == email))).scalar_one_or_none()
    if user is None:
        user = User(
            email=email, full_name="Demo User",
            hashed_password=await get_password_hash_async(
                password or os.getenv("DEMO_USER_PASSWORD")
                or DEMO_DEFAULT_PASSWORD),
        )
        db.add(user)
        await db.flush()

    project = (await db.execute(
        select(Project).where(Project.user_id == user.id,
                              Project.name == DEMO_PROJECT_NAME))
    ).scalar_one_or_none()

    if project is not None and not force:
        timeline = (await db.execute(
            select(Timeline).where(Timeline.project_id == project.id)
            .order_by(Timeline.version_number.desc()))).scalars().first()
        if timeline is not None:
            clips = (timeline.timeline_json.get("tracks") or [{}])[0].get("clips") or []
            if clips:
                return {"created": False, "user_id": str(user.id),
                        "email": email, "project_id": str(project.id),
                        "timeline_id": str(timeline.id),
                        "clip_count": len(clips),
                        "total_duration": timeline.total_duration}
    if project is not None and force:
        await db.delete(project)  # cascades assets + timelines
        await db.flush()
        project = None

    if project is None:
        project = Project(
            user_id=user.id, name=DEMO_PROJECT_NAME,
            description="Seeded sample project (demo media generated "
                        "locally by FFmpeg). Editor/timeline try karne "
                        "ke liye; apna footage upload karke badal sakte ho.",
            platform="youtube", status="draft")
        db.add(project)
        await db.flush()

    assets: list[MediaAsset] = []
    for filename, source, tone_hz, _role, _label in _CLIPS:
        storage_key = f"demo/{project.id}/{filename}"
        dest = Path(storage.get_path(storage_key))
        if not dest.is_file() or dest.stat().st_size == 0:
            await _generate_clip(ffmpeg, dest, source, tone_hz)
        asset = MediaAsset(
            project_id=project.id, original_filename=filename,
            storage_key=storage_key, media_type=MediaType.VIDEO,
            mime_type="video/mp4", file_size=dest.stat().st_size,
            checksum=_sha256(dest), duration=_CLIP_SECONDS,
            width=1280, height=720, fps=30.0,
            video_codec="h264", audio_codec="aac",
            status=MediaStatus.READY)
        db.add(asset)
        assets.append(asset)
    await db.flush()

    clips = []
    for idx, (asset, (_fn, _src, _tone, role, label)) in enumerate(
            zip(assets, _CLIPS)):
        clips.append({
            "id": str(uuid.uuid4()), "type": "video",
            "source": {"storage_key": asset.storage_key,
                       "media_asset_id": str(asset.id)},
            "source_start": 0.0, "source_end": _CLIP_SECONDS,
            "timeline_start": idx * _CLIP_SECONDS,
            "timeline_duration": _CLIP_SECONDS,
            "sequence_order": idx,
            "properties": {"role": role, "label": label, "demo": True},
        })
    total = _CLIP_SECONDS * len(clips)
    timeline_json = normalize_timeline({
        "version": 1, "schema": TIMELINE_SCHEMA,
        "resolution_width": 1280, "resolution_height": 720,
        "aspect_ratio": "16:9", "duration": total, "total_duration": total,
        "tracks": [{"id": "video-1", "type": "video", "track_index": 0,
                    "clips": clips}],
        "graphics_layers": [
            {"id": str(uuid.uuid4()), "layer_type": "title",
             "content": "Demo Project", "start_time": 0.0, "duration": 3.0,
             "font_size": 56, "font_color": "#FFFFFF",
             "font_family": "Arial", "position_x": 0.5, "position_y": 0.15,
             "background_color": "#000000AA", "opacity": 1.0,
             "text_style": "flat",
             "animation": {"type": "fade", "duration": 0.3}},
            {"id": str(uuid.uuid4()), "layer_type": "subtitle",
             "content": "Ye demo caption hai — asal captions ke liye "
                        "footage upload karke transcription on karo",
             "start_time": 0.5, "duration": 3.5,
             "font_size": 40, "font_color": "#FFFFFF",
             "font_family": "Arial", "position_x": 0.5, "position_y": 0.9,
             "background_color": "#000000AA", "opacity": 1.0,
             "text_style": "flat",
             "animation": {"type": "fade", "duration": 0.3}},
        ],
        "audio_settings": {"master_volume": 1.0, "normalize": True,
                           "ducking": True},
        "metadata": {"demo_seed": True,
                     "note": "Sample timeline; clips FFmpeg-generated "
                             "demo media hain, user footage nahi."},
    })
    errors = validate_timeline(timeline_json)
    if errors:
        raise DemoSeedError(f"seeded timeline invalid: {errors}")

    timeline = Timeline(project_id=project.id, version_number=1,
                        timeline_json=timeline_json, total_duration=total,
                        status=TimelineStatus.DRAFT)
    db.add(timeline)
    await db.commit()
    await db.refresh(project)
    await db.refresh(timeline)
    return {"created": True, "user_id": str(user.id), "email": email,
            "project_id": str(project.id), "timeline_id": str(timeline.id),
            "clip_count": len(clips), "total_duration": total}
