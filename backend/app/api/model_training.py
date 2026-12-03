"""Model Training & Registry API (Phase 27)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.services.model_training import ModelTrainer

router = APIRouter()
trainer = ModelTrainer(dataset_path="data/datasets")


class PipelineRunRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    model_type: str = "RANKING"
    version: Optional[str] = None
    dataset_filename: Optional[str] = None
    l2_reg: float = Field(0.05, ge=0.0, le=100.0)


class PredictRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    model_type: str = "RANKING"
    features: Dict[str, Any]


@router.get("/models")
async def list_registered_models(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return {"models": await trainer.list_models(db)}


@router.post("/run_pipeline")
async def run_pipeline(
    body: Optional[PipelineRunRequest] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    req = body or PipelineRunRequest()
    record = await trainer.register_training_run(
        db,
        model_type=req.model_type,
        version=req.version,
        dataset_filename=req.dataset_filename,
        owner_id=str(current_user.id),
        l2_reg=req.l2_reg,
    )
    return {
        "status": f"Pipeline finished in {record['status']} status.",
        "model": record,
    }


@router.post("/models/{model_id}/promote")
async def promote_model(
    model_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return {"status": "promoted", "model": await trainer.promote_model(db, model_id)}


@router.post("/models/{model_id}/rollback")
async def rollback_model(
    model_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return {"status": "rolled_back", "model": await trainer.rollback_model(db, model_id)}


@router.post("/predict")
async def predict_with_model(
    body: PredictRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await trainer.score_features(
        db,
        model_type=body.model_type,
        features=body.features,
    )
