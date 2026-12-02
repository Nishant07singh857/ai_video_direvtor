"""Privacy & GDPR Governance API (Phase 40)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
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
