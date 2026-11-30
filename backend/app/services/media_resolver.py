"""Resolve owned media assets or validated local paths for media-processing endpoints."""

from __future__ import annotations

import os
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media import MediaAsset
from app.models.project import Project
from app.models.user import User
from app.services.storage import get_storage_service


async def resolve_media_path(
    *,
    db: AsyncSession,
    current_user: User,
    media_id: Optional[str] = None,
    file_path: Optional[str] = None,
) -> str:
    """Resolve a playable/processible filesystem path from an owned media_id or validated path."""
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

        storage = get_storage_service()
        resolved = storage.get_path(asset.storage_key)
        if not os.path.exists(resolved):
            raise HTTPException(status_code=404, detail="Media file not found in storage")
        return resolved

    if file_path and os.path.exists(file_path):
        return file_path

    raise HTTPException(status_code=404, detail="File not found")
