"""Resolve owned media assets or validated local paths for media-processing endpoints."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.media import MediaAsset
from app.models.project import Project
from app.models.user import User
from app.services.storage import get_storage_service


def _is_under_root(candidate: Path, root: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


async def resolve_media_path(
    *,
    db: AsyncSession,
    current_user: User,
    media_id: Optional[str] = None,
    file_path: Optional[str] = None,
) -> str:
    """Resolve a playable/processible filesystem path from an owned media_id or validated owned storage path."""
    storage = get_storage_service()
    storage_root = Path(getattr(storage, "root", None) or settings.MEDIA_STORAGE_ROOT).resolve()

    if media_id:
        try:
            media_uuid = UUID(str(media_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid media_id UUID") from exc

        stmt = (
            select(MediaAsset)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(MediaAsset.id == media_uuid, Project.user_id == current_user.id)
        )
        asset = (await db.execute(stmt)).scalar_one_or_none()
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found")

        resolved = Path(storage.get_path(asset.storage_key)).resolve()
        if not _is_under_root(resolved, storage_root):
            raise HTTPException(status_code=403, detail="Media path escapes storage root")
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail="Media file not found in storage")
        return str(resolved)

    if file_path:
        raw = str(file_path).strip()
        if ".." in Path(raw).parts:
            raise HTTPException(status_code=400, detail="Path traversal is not permitted")

        # Treat relative storage_key or path inside storage_root uniformly and require DB ownership
        try:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = (storage_root / candidate).resolve()
            else:
                candidate = candidate.resolve()
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid file path") from exc

        if not _is_under_root(candidate, storage_root):
            raise HTTPException(status_code=403, detail="Access denied: path outside media storage root")

        rel_key = candidate.relative_to(storage_root).as_posix()
        owned_stmt = (
            select(MediaAsset)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(Project.user_id == current_user.id, MediaAsset.storage_key == rel_key)
        )
        owned_asset = (await db.execute(owned_stmt)).scalar_one_or_none()
        if not owned_asset:
            raise HTTPException(status_code=403, detail="Access denied: media asset not owned by user")
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="File not found")
        return str(candidate)

    raise HTTPException(status_code=404, detail="File not found")
