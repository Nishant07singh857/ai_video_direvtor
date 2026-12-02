"""Model Training & Model Registry Service (Phase 27): Real ModelRegistry governance."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.learning import ModelRegistry, ModelStatus


class ModelTrainer:
    """Manages training dataset evaluation and DB-backed ModelRegistry lifecycle."""

    def __init__(
        self, dataset_path: str = "data/datasets", model_config: Optional[Dict[str, Any]] = None
    ) -> None:
        self.dataset_path = Path(dataset_path)
        self.config = model_config or {}

    def _inspect_dataset(self, filename: Optional[str] = None) -> Dict[str, Any]:
        self.dataset_path.mkdir(parents=True, exist_ok=True)
        files = (
            [self.dataset_path / Path(filename).name]
            if filename
            else sorted(self.dataset_path.glob("*.jsonl"))
        )
        valid_records = 0
        malformed = 0
        for fp in files:
            if not fp.is_file():
                continue
            with open(fp, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        json.loads(line)
                        valid_records += 1
                    except json.JSONDecodeError:
                        malformed += 1
        train_count = int(valid_records * 0.8)
        val_count = valid_records - train_count
        return {
            "files_scanned": len([p for p in files if p.is_file()]),
            "valid_records": valid_records,
            "malformed_records": malformed,
            "train_split": train_count,
            "val_split": val_count,
        }

    async def register_training_run(
        self,
        db: AsyncSession,
        *,
        model_type: str = "RANKING",
        version: Optional[str] = None,
        dataset_filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        stats = self._inspect_dataset(dataset_filename)
        run_id = f"run-{uuid.uuid4().hex[:10]}"
        ver = version or datetime.now(UTC).strftime("v%Y.%m.%d.%H%M%S")

        entry = ModelRegistry(
            model_type=model_type.upper(),
            version=ver,
            dataset_version=dataset_filename or "latest-jsonl",
            training_run_id=run_id,
            metrics=stats,
            status=ModelStatus.SHADOW,
        )
        db.add(entry)
        await db.commit()
        await db.refresh(entry)
        return self._serialize(entry)

    async def list_models(self, db: AsyncSession) -> List[Dict[str, Any]]:
        rows = (
            await db.execute(
                select(ModelRegistry).order_by(ModelRegistry.created_at.desc())
            )
        ).scalars().all()
        return [self._serialize(r) for r in rows]

    async def promote_model(self, db: AsyncSession, model_id: str) -> Dict[str, Any]:
        try:
            m_uuid = UUID(str(model_id))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid model_id UUID") from exc

        target = (
            await db.execute(
                select(ModelRegistry).where(ModelRegistry.model_id == m_uuid)
            )
        ).scalar_one_or_none()
        if not target:
            raise HTTPException(status_code=404, detail="Model version not found")

        existing_prod = (
            await db.execute(
                select(ModelRegistry).where(
                    ModelRegistry.model_type == target.model_type,
                    ModelRegistry.status == ModelStatus.PRODUCTION,
                    ModelRegistry.model_id != target.model_id,
                )
            )
        ).scalars().all()
        for prev in existing_prod:
            prev.status = ModelStatus.RETIRED

        target.status = ModelStatus.PRODUCTION
        target.deployed_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(target)
        return self._serialize(target)

    @staticmethod
    def _serialize(m: ModelRegistry) -> Dict[str, Any]:
        return {
            "model_id": str(m.model_id),
            "model_type": m.model_type,
            "version": m.version,
            "dataset_version": m.dataset_version,
            "training_run_id": m.training_run_id,
            "metrics": m.metrics or {},
            "status": m.status.value if hasattr(m.status, "value") else str(m.status),
            "created_at": m.created_at.isoformat() if m.created_at else None,
            "deployed_at": m.deployed_at.isoformat() if m.deployed_at else None,
        }
