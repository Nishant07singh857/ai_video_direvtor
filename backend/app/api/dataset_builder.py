"""Dataset Builder API (Phase 26): Privacy-checked training dataset extraction."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.services.dataset_builder import DatasetBuilder
from app.services.privacy import PrivacyManager, PrivacyViolationError

router = APIRouter()
dataset_builder = DatasetBuilder()
privacy_manager = PrivacyManager()


class ExportRequest(BaseModel):
    filename: str = "dataset.jsonl"
    require_opt_in: bool = True


@router.get("/list")
async def list_datasets(current_user: User = Depends(get_current_user)):
    return {"datasets": dataset_builder.list_exported_datasets()}


@router.post("/extract")
async def extract_decisions(
    require_opt_in: bool = True,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Consent is mandatory; require_opt_in=False cannot bypass it.
    try:
        await privacy_manager.assert_training_allowed(db, current_user)
        data = await dataset_builder.extract_user_training_records(db, current_user)
    except (PrivacyViolationError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"count": len(data), "decisions": data}


@router.post("/export")
async def export_dataset(
    request: ExportRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await privacy_manager.assert_training_allowed(db, current_user)
        data = await dataset_builder.extract_user_training_records(db, current_user)
    except (PrivacyViolationError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    filepath = dataset_builder.export_to_jsonl(data, request.filename)
    return {"status": "success", "records": len(data), "filepath": filepath}
