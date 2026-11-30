"""Autosave Service — auto-snapshots active timelines every 5 minutes."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.services.version_store import pack_project_versions, unpack_project_versions

logger = logging.getLogger(__name__)


class AutosaveService:
    """Background service that auto-snapshots all active timelines."""

    def __init__(self, interval_seconds: int = 300):
        self.interval = interval_seconds
        self._task: asyncio.Task | None = None
        self._running = False

    async def _autosave_loop(self) -> None:
        engine = create_async_engine(settings.DATABASE_URL, echo=False)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        while self._running:
            await asyncio.sleep(self.interval)
            if not self._running:
                break
            try:
                await self._run_autosave(session_factory)
            except Exception as exc:
                logger.error("Autosave loop error: %s", exc)

        await engine.dispose()

    async def _run_autosave(self, session_factory) -> None:
        from app.models.phase4 import Timeline
        from app.models.project import Project

        async with session_factory() as db:
            tl_result = await db.execute(select(Timeline))
            timelines = tl_result.scalars().all()
            saved = 0
            for tl in timelines:
                if not tl.timeline_json:
                    continue
                proj_result = await db.execute(
                    select(Project).where(Project.id == tl.project_id)
                )
                project = proj_result.scalar_one_or_none()
                if not project:
                    continue

                plain_desc, versions = unpack_project_versions(project.description)
                version_number = len(versions) + 1

                snapshot = {
                    "version_id": str(uuid4()),
                    "version_number": version_number,
                    "label": f"Autosave {datetime.now(UTC).strftime('%H:%M')}",
                    "timeline_id": str(tl.id),
                    "timeline_snapshot_json": tl.timeline_json,
                    "created_at": datetime.now(UTC).isoformat(),
                    "is_autosave": True,
                }
                versions.append(snapshot)

                # Keep only latest 20 autosaves; manual saves are kept forever.
                autosaves = [v for v in versions if v.get("is_autosave")]
                if len(autosaves) > 20:
                    oldest_id = autosaves[0]["version_id"]
                    versions = [v for v in versions if v.get("version_id") != oldest_id]

                project.description = pack_project_versions(plain_desc, versions)
                db.add(project)
                saved += 1

            if saved:
                await db.commit()
                logger.info("Autosave: snapshot saved for %d timeline(s)", saved)

    def start(self) -> None:
        if not self._running:
            self._running = True
            self._task = asyncio.create_task(self._autosave_loop())
            logger.info("Autosave service started (interval=%ds)", self.interval)

    def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
        logger.info("Autosave service stopped")


_autosave_service = AutosaveService(interval_seconds=300)


def get_autosave_service() -> AutosaveService:
    return _autosave_service
