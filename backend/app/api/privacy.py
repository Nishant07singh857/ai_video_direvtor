"""Privacy & GDPR Governance API (Phase 40)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.security import verify_password_async
from app.models import User
from app.services.privacy import PrivacyManager

router = APIRouter()
privacy_manager = PrivacyManager()


class PrivacyUpdateRequest(BaseModel):
    ai_training_opt_in: Optional[bool] = None
    analytics_opt_in: Optional[bool] = None
    retention_days: Optional[int] = Field(None, ge=7, le=3650)


@router.get("/settings")
async def get_privacy_settings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await privacy_manager.get_settings(db, current_user)


@router.put("/settings")
async def update_privacy_settings(
    body: PrivacyUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await privacy_manager.update_settings(
        db,
        current_user,
        ai_training_opt_in=body.ai_training_opt_in,
        analytics_opt_in=body.analytics_opt_in,
        retention_days=body.retention_days,
    )


@router.get("/export")
async def export_my_data(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await privacy_manager.export_user_data(db, current_user)


class DeleteAccountRequest(BaseModel):
    password: str = Field(..., min_length=1)


@router.delete("/account")
async def delete_my_account(
    body: DeleteAccountRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Erase the account: password-confirmed, rows cascade (projects,
    media rows, preferences, sessions via token_version + row removal),
    media files deleted best-effort after the DB commit."""
    if not await verify_password_async(body.password, current_user.hashed_password):
        raise HTTPException(status_code=401, detail="Password is incorrect")
    from sqlalchemy import select as _select

    from app.models.media import MediaAsset
    from app.models.project import Project

    keys = (
        await db.execute(
            _select(MediaAsset.storage_key)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(Project.user_id == current_user.id)
        )
    ).scalars().all()
    await db.delete(current_user)
    await db.commit()
    deleted_files = 0
    try:
        from app.services.storage import get_storage_service

        storage = get_storage_service()
        for key in keys:
            try:
                if storage.delete(key):
                    deleted_files += 1
            except Exception:
                pass  # account is gone; orphan file is operator cleanup
    except Exception:
        pass
    return {"status": "account_deleted", "media_files_deleted": deleted_files}
