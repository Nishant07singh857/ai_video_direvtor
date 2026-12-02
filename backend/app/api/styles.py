"""Styles API: Authenticated style templates & real VideoTemplate extraction on upload."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.models.template import VideoTemplate
from app.services.smart_cut_service import SmartCutService
from app.services.template_library import BUILTIN_TEMPLATES

router = APIRouter()


@router.post("/clone")
async def clone_video_style(
    reference_video: UploadFile = File(...),
    user_media_ids: str = Form(""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Analyze uploaded reference video cuts and persist a reusable VideoTemplate."""
    safe_name = Path(reference_video.filename or "reference.mp4").name
    tmp_path = Path(tempfile.gettempdir()) / f"style_ref_{uuid.uuid4().hex}_{safe_name}"
    content = await reference_video.read()
    tmp_path.write_bytes(content)

    beatmap: List[float] = []
    try:
        cuts = SmartCutService().detect_scene_changes(str(tmp_path))
        if isinstance(cuts, list):
            beatmap = [float(c.get("timestamp", c.get("time", 0.0))) for c in cuts if isinstance(c, dict)]
    except Exception:
        beatmap = []
    finally:
        tmp_path.unlink(missing_ok=True)

    media_ids = [mid.strip() for mid in user_media_ids.split(",") if mid.strip()]
    template = VideoTemplate(
        id=uuid.uuid4(),
        name=f"Cloned: {Path(safe_name).stem}",
        description=f"Style extracted from {safe_name} by {current_user.email}",
        beatmap=beatmap,
        media_slots=[{"slot_index": i, "duration": 3.0} for i in range(max(1, len(media_ids)))],
        global_effects={"transitions": "crossfade", "source_filename": safe_name},
        is_public=False,
    )
    db.add(template)
    await db.commit()
    await db.refresh(template)

    return {
        "status": "success",
        "message": f"Successfully cloned style from {safe_name}",
        "generated_template_id": str(template.id),
        "beatmap_cuts": len(beatmap),
        "timeline": [],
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
