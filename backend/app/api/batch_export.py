import re
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.media import MediaAsset
from app.models.project import Project
from app.models.user import User
from app.services.batch_export_service import PRESET_ARGS, get_batch_export_service
from app.services.media_resolver import resolve_media_path

router = APIRouter()

AVAILABLE_PRESETS = list(PRESET_ARGS.keys())


class BatchExportRequest(BaseModel):
    input_path: Optional[str] = None
    media_id: Optional[str] = None
    project_id: Optional[str] = None
    # Accepted for backward compatibility but IGNORED: honoring a
    # client-supplied output_dir is an arbitrary-file-write primitive
    # (ffmpeg -y overwrites). Output is always server-generated under
    # MEDIA_STORAGE_ROOT and returned in the response.
    output_dir: Optional[str] = None
    # Bounded fan-out per request (ffmpeg concurrency is capped in the service).
    presets: List[str] = Field(default_factory=lambda: ["youtube_1080p", "instagram_reels"], max_length=10)
    base_name: str = "export"


@router.get("/presets")
async def list_presets(current_user: User = Depends(get_current_user)):
    return {"presets": AVAILABLE_PRESETS}


@router.post("/start")
async def start_batch_export(
    body: BatchExportRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    media_id = body.media_id
    # If project_id is provided without explicit media_id/input_path, pick the first ready video asset.
    if not media_id and not body.input_path and body.project_id:
        try:
            proj_uuid = uuid.UUID(str(body.project_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid project_id UUID") from exc
        stmt = (
            select(MediaAsset)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(Project.id == proj_uuid, Project.user_id == current_user.id)
            .order_by(MediaAsset.created_at.desc())
        )
        asset = (await db.execute(stmt)).scalars().first()
        if not asset:
            raise HTTPException(status_code=404, detail="No media assets found in project for batch export")
        media_id = str(asset.id)

    resolved_input = await resolve_media_path(
        db=db, current_user=current_user, media_id=media_id, file_path=body.input_path
    )

    invalid = [p for p in body.presets if p not in AVAILABLE_PRESETS]
    if invalid:
        raise HTTPException(status_code=400, detail=f"Unknown presets: {invalid}. Valid: {AVAILABLE_PRESETS}")

    output_dir = str(Path(settings.MEDIA_STORAGE_ROOT) / "batch_exports" / uuid.uuid4().hex)
    # base_name becomes a filename component in the service; strip any
    # directory/traversal content so it cannot escape output_dir.
    safe_base_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(body.base_name).name).strip(".") or "export"
    svc = get_batch_export_service()
    results = await svc.batch_export(resolved_input, output_dir, body.presets, safe_base_name[:64])

    success_count = sum(1 for r in results if r["success"])
    return {
        "total": len(results),
        "succeeded": success_count,
        "failed": len(results) - success_count,
        "output_dir": output_dir,
        "results": results,
    }
