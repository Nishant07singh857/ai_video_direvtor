"""Model Training & Model Registry Service (Phase 27): NumPy Ridge trainer.

Honesty contract: training uses ONLY rows with a real label
(``target_score``/``quality_score``/``label``). Unlabelled rows are
excluded and counted; they are never given a synthesised target. Fewer
than ``MIN_REAL_LABELLED_ROWS`` labelled rows is a 400, not a model.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

import numpy as np
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.learning import AIErrorEvent, ModelRegistry, ModelStatus

MIN_REAL_LABELLED_ROWS = 5

FEATURE_NAMES = (
    "clip_count",
    "avg_shot_duration",
    "motion_score",
    "audio_energy",
    "pacing_variance",
    "error_penalty",
)


class ModelTrainer:
    """Real dataset cleaning/splitting/training/validation + DB-backed ModelRegistry lifecycle."""

    def __init__(
        self, dataset_path: str = "data/datasets", model_config: Optional[Dict[str, Any]] = None
    ) -> None:
        self.dataset_path = Path(dataset_path)
        self.config = model_config or {}

    def _model_dir(self, model_type: str) -> Path:
        root = Path(settings.MEDIA_STORAGE_ROOT).resolve() / "models" / model_type.upper()
        root.mkdir(parents=True, exist_ok=True)
        return root

    @staticmethod
    def _features(raw: Dict[str, Any]) -> List[float]:
        return [
            min(float(raw.get("clip_count", 6.0)), 100.0) / 100.0,
            min(float(raw.get("avg_shot_duration", 2.5)), 30.0) / 30.0,
            max(0.0, min(float(raw.get("motion_score", 0.5)), 1.0)),
            max(0.0, min(float(raw.get("audio_energy", 0.5)), 1.0)),
            max(0.0, min(float(raw.get("pacing_variance", 0.25)), 1.0)),
            max(0.0, min(float(raw.get("error_penalty", 0.1)), 1.0)),
        ]

    @staticmethod
    def _real_label(raw: Dict[str, Any]) -> Optional[float]:
        """Return the row's real label, or None if unlabelled/invalid.

        A missing or non-numeric target is NOT replaced with a heuristic:
        the caller excludes and counts such rows.
        """
        target = raw.get("target_score", raw.get("quality_score", raw.get("label")))
        if target is None or isinstance(target, bool):
            return None
        try:
            value = float(target)
        except (TypeError, ValueError):
            return None
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return max(0.0, min(1.0, value))

    @classmethod
    def _featurize_sample(cls, raw: Dict[str, Any]) -> Tuple[List[float], float]:
        label = cls._real_label(raw)
        if label is None:
            raise ValueError("unlabelled training row: no real target_score/quality_score/label")
        return cls._features(raw), label

    async def _load_and_clean_records(
        self,
        db: AsyncSession,
        filename: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        self.dataset_path.mkdir(parents=True, exist_ok=True)
        files = (
            [self.dataset_path / Path(filename).name]
            if filename
            else sorted(self.dataset_path.glob("*.jsonl"))
        )
        cleaned: List[Dict[str, Any]] = []
        malformed = 0
        seen_hashes: set[str] = set()

        for fp in files:
            if not fp.is_file():
                continue
            with open(fp, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                        if not isinstance(obj, dict):
                            malformed += 1
                            continue
                        canon = json.dumps(obj, sort_keys=True)
                        if canon not in seen_hashes:
                            seen_hashes.add(canon)
                            cleaned.append(obj)
                    except json.JSONDecodeError:
                        malformed += 1

        data_source = "jsonl"
        # Error events carry no quality label, so they are counted as
        # unlabelled and excluded -- never turned into synthetic targets.
        unlabelled_error_events = 0
        labelled_so_far = sum(1 for r in cleaned if self._real_label(r) is not None)
        if labelled_so_far < MIN_REAL_LABELLED_ROWS:
            err_rows = (
                await db.execute(select(AIErrorEvent).order_by(AIErrorEvent.created_at.desc()).limit(50))
            ).scalars().all()
            unlabelled_error_events = len(err_rows)

        labelled = [r for r in cleaned if self._real_label(r) is not None]
        excluded_unlabelled = (len(cleaned) - len(labelled)) + unlabelled_error_events
        if len(labelled) < MIN_REAL_LABELLED_ROWS:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Insufficient real training samples (insufficient real training data): "
                    f"{len(labelled)} labelled row(s), {excluded_unlabelled} unlabelled row(s) excluded, "
                    f"minimum {MIN_REAL_LABELLED_ROWS} labelled rows required "
                    "(target_score/quality_score/label); unlabelled rows are never given synthetic targets"
                ),
            )

        stats = {
            "files_scanned": len([p for p in files if p.is_file()]),
            "valid_records": len(labelled),
            "labelled_records": len(labelled),
            "excluded_unlabelled_records": excluded_unlabelled,
            "malformed_records": malformed,
            "data_source": data_source,
        }
        return labelled, stats

    def _train_ridge_model(
        self,
        records: List[Dict[str, Any]],
        *,
        l2_reg: float = 0.05,
        seed: int = 42,
    ) -> Dict[str, Any]:
        featurized = [self._featurize_sample(r) for r in records]
        X = np.asarray([row[0] for row in featurized], dtype=np.float64)
        y = np.asarray([row[1] for row in featurized], dtype=np.float64)

        rng = np.random.default_rng(seed)
        idx = rng.permutation(len(X))
        X, y = X[idx], y[idx]

        val_size = max(1, int(round(len(X) * 0.2)))
        split_at = max(1, len(X) - val_size)
        X_train, y_train = X[:split_at], y[:split_at]
        X_val, y_val = X[split_at:], y[split_at:]

        # Bias-augmented Ridge closed form: (X_b^T X_b + alpha * R)^-1 X_b^T y
        X_tr_b = np.hstack([X_train, np.ones((X_train.shape[0], 1), dtype=np.float64)])
        X_va_b = np.hstack([X_val, np.ones((X_val.shape[0], 1), dtype=np.float64)])
        reg = np.eye(X_tr_b.shape[1], dtype=np.float64) * l2_reg
        reg[-1, -1] = 0.0  # do not penalize intercept

        theta = np.linalg.solve(X_tr_b.T @ X_tr_b + reg, X_tr_b.T @ y_train)
        weights = theta[:-1]
        bias = float(theta[-1])

        train_preds = np.clip(X_tr_b @ theta, 0.0, 1.0)
        val_preds = np.clip(X_va_b @ theta, 0.0, 1.0)

        train_mse = float(np.mean((train_preds - y_train) ** 2))
        val_mse = float(np.mean((val_preds - y_val) ** 2))
        val_mae = float(np.mean(np.abs(val_preds - y_val)))
        baseline_preds = np.full_like(y_val, float(np.mean(y_train)))
        baseline_mse = float(np.mean((baseline_preds - y_val) ** 2))

        return {
            "weights": weights,
            "bias": bias,
            "train_split": int(len(X_train)),
            "val_split": int(len(X_val)),
            "train_mse": round(train_mse, 6),
            "val_mse": round(val_mse, 6),
            "val_mae": round(val_mae, 6),
            "baseline_val_mse": round(baseline_mse, 6),
            "benchmark_passed": bool(val_mse <= baseline_mse + 1e-4),
        }

    async def register_training_run(
        self,
        db: AsyncSession,
        *,
        model_type: str = "RANKING",
        version: Optional[str] = None,
        dataset_filename: Optional[str] = None,
        owner_id: Optional[str] = None,
        l2_reg: float = 0.05,
    ) -> Dict[str, Any]:
        records, ds_stats = await self._load_and_clean_records(db, dataset_filename)
        run_id = f"run-{uuid.uuid4().hex[:10]}"
        ver = version or f"v{datetime.now(UTC).strftime('%Y.%m.%d.%H%M%S')}-{uuid.uuid4().hex[:4]}"
        mtype = model_type.upper()

        trained = self._train_ridge_model(records, l2_reg=l2_reg)
        artifact_path = self._model_dir(mtype) / f"{ver}.npz"
        np.savez(
            artifact_path,
            weights=trained["weights"],
            bias=np.asarray([trained["bias"]], dtype=np.float64),
            feature_names=np.asarray(FEATURE_NAMES),
        )

        status = ModelStatus.SHADOW if trained["benchmark_passed"] else ModelStatus.FAILED
        metrics_payload = {
            **ds_stats,
            "train_split": trained["train_split"],
            "val_split": trained["val_split"],
            "train_mse": trained["train_mse"],
            "val_mse": trained["val_mse"],
            "val_mae": trained["val_mae"],
            "baseline_val_mse": trained["baseline_val_mse"],
            "benchmark_passed": trained["benchmark_passed"],
            "parameters": {"l2_reg": l2_reg, "features": list(FEATURE_NAMES)},
            "owner_id": owner_id,
            "artifact_path": str(artifact_path),
            "pipeline_stages": ["CLEAN", "LABEL", "SPLIT", "TRAIN", "VALIDATE", "BENCHMARK", status.value],
        }

        entry = ModelRegistry(
            model_type=mtype,
            version=ver,
            dataset_version=dataset_filename or ds_stats["data_source"],
            training_run_id=run_id,
            metrics=metrics_payload,
            status=status,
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
        if target.status == ModelStatus.FAILED:
            raise HTTPException(status_code=400, detail="Cannot promote a FAILED model version")

        existing_prod = (
            await db.execute(
                select(ModelRegistry).where(
                    ModelRegistry.model_type == target.model_type,
                    ModelRegistry.status == ModelStatus.PRODUCTION,
                    ModelRegistry.model_id != target.model_id,
                )
            )
        ).scalars().all()
        prev_version: Optional[str] = None
        for prev in existing_prod:
            prev_version = prev_version or prev.version
            prev.status = ModelStatus.RETIRED

        target.rollback_version = prev_version or target.rollback_version
        target.status = ModelStatus.PRODUCTION
        target.deployed_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(target)
        return self._serialize(target)

    async def rollback_model(self, db: AsyncSession, model_id: str) -> Dict[str, Any]:
        """Roll back to a target historical version or to a PRODUCTION model's stored rollback_version."""
        try:
            m_uuid = UUID(str(model_id))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid model_id UUID") from exc

        requested = (
            await db.execute(select(ModelRegistry).where(ModelRegistry.model_id == m_uuid))
        ).scalar_one_or_none()
        if not requested:
            raise HTTPException(status_code=404, detail="Model version not found")

        restore_target = requested
        if requested.status == ModelStatus.PRODUCTION:
            if not requested.rollback_version:
                raise HTTPException(status_code=400, detail="No rollback_version recorded for active model")
            fallback = (
                await db.execute(
                    select(ModelRegistry)
                    .where(
                        ModelRegistry.model_type == requested.model_type,
                        ModelRegistry.version == requested.rollback_version,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if not fallback:
                raise HTTPException(status_code=404, detail="Recorded rollback version no longer exists")
            restore_target = fallback

        if restore_target.status == ModelStatus.FAILED:
            raise HTTPException(status_code=400, detail="Cannot roll back to a FAILED model")

        current_prod = (
            await db.execute(
                select(ModelRegistry).where(
                    ModelRegistry.model_type == restore_target.model_type,
                    ModelRegistry.status == ModelStatus.PRODUCTION,
                    ModelRegistry.model_id != restore_target.model_id,
                )
            )
        ).scalars().all()
        for active in current_prod:
            active.status = ModelStatus.RETIRED

        restore_target.status = ModelStatus.PRODUCTION
        restore_target.deployed_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(restore_target)
        return self._serialize(restore_target)

    async def score_features(
        self,
        db: AsyncSession,
        *,
        model_type: str = "RANKING",
        features: Dict[str, Any],
    ) -> Dict[str, Any]:
        mtype = model_type.upper()
        active = (
            await db.execute(
                select(ModelRegistry)
                .where(
                    ModelRegistry.model_type == mtype,
                    ModelRegistry.status.in_([ModelStatus.PRODUCTION, ModelStatus.SHADOW]),
                )
                .order_by(ModelRegistry.deployed_at.desc(), ModelRegistry.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if not active:
            raise HTTPException(status_code=404, detail=f"No trained {mtype} model found")

        artifact = (active.metrics or {}).get("artifact_path")
        if not artifact or not Path(artifact).is_file():
            raise HTTPException(status_code=404, detail="Model weight artifact file missing")

        vec = self._features(features)
        with np.load(artifact) as data:
            weights = data["weights"]
            bias = float(data["bias"][0])
        raw_score = float(np.dot(np.asarray(vec, dtype=np.float64), weights) + bias)
        score = round(max(0.0, min(1.0, raw_score)), 4)
        return {
            "model_id": str(active.model_id),
            "model_type": active.model_type,
            "version": active.version,
            "status": active.status.value if hasattr(active.status, "value") else str(active.status),
            "predicted_score": score,
        }

    @staticmethod
    def _serialize(m: ModelRegistry) -> Dict[str, Any]:
        return {
            "model_id": str(m.model_id),
            "model_type": m.model_type,
            "version": m.version,
            "dataset_version": m.dataset_version,
            "training_run_id": m.training_run_id,
            "rollback_version": m.rollback_version,
            "metrics": m.metrics or {},
            "status": m.status.value if hasattr(m.status, "value") else str(m.status),
            "created_at": m.created_at.isoformat() if m.created_at else None,
            "deployed_at": m.deployed_at.isoformat() if m.deployed_at else None,
        }
