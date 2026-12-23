"""
Celery tasks for isolated AI and media-analysis workloads (Phase 47).
Routed to the dedicated `ai_analysis` worker queue so GPU/AI inference never blocks renders.
"""

import asyncio
import uuid

from celery import shared_task

from app.core import database
from app.workers import DeadLetterTask


@shared_task(bind=True, base=DeadLetterTask, name="app.workers.ai_tasks.analyze_media_ai_job")
def analyze_media_ai_job(self, media_asset_id: str) -> dict:
    """Run asynchronous media analysis (scenes, shots, transcript) on an AI worker."""
    return asyncio.run(_analyze_media_ai_async(uuid.UUID(media_asset_id)))


async def _analyze_media_ai_async(media_asset_id: uuid.UUID) -> dict:
    from app.services.media_analysis import get_media_analysis_service

    svc = get_media_analysis_service()
    async with database.async_session_maker() as db:
        result = await svc.analyze_media(db=db, media_id=media_asset_id)
        return {"success": True, "media_asset_id": str(media_asset_id), "result": result}


@shared_task(bind=True, base=DeadLetterTask, name="app.workers.ai_tasks.train_model_registry_job")
def train_model_registry_job(self, model_type: str = "RANKING", dataset_filename: str | None = None) -> dict:
    """Train and benchmark a candidate AI model version in SHADOW status."""
    return asyncio.run(_train_model_registry_async(model_type, dataset_filename))


async def _train_model_registry_async(model_type: str, dataset_filename: str | None) -> dict:
    from app.services.model_training import ModelTrainer

    trainer = ModelTrainer(dataset_path="data/datasets")
    async with database.async_session_maker() as db:
        record = await trainer.register_training_run(
            db,
            model_type=model_type,
            dataset_filename=dataset_filename,
        )
        return {"success": True, "model": record}
