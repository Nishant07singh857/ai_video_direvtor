"""Autosave Service — auto-snapshots recently-changed timelines every 5 minutes.

Architecture P0-3 bounds, until a real ``project_versions`` table lands:
- Single runner: a Redis ``SET NX`` lock, so N API workers + the Celery beat
  task cannot all snapshot at once. In production a lock-backend failure
  skips the run (fail closed); in dev/test it proceeds (no Redis required).
- Only-recent: queries timelines with ``updated_at`` after a watermark
  (advanced only on a successful, lock-holding run), joined to projects in
  ONE query (no N+1), capped at ``batch_limit`` rows per run.
- Bounded versions in ``project.description``: at most ``MAX_AUTOSAVES``
  autosaves and ``MAX_TOTAL_VERSIONS`` versions total per project; oldest
  autosaves are pruned first, then oldest manual versions. Unchanged
  timelines (identical to their latest autosave) are not re-snapshotted.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.services.version_store import pack_project_versions, unpack_project_versions

logger = logging.getLogger(__name__)

MAX_AUTOSAVES = 20
MAX_TOTAL_VERSIONS = 50
DEFAULT_BATCH_LIMIT = 200
_LOCK_KEY = "autosave:leader-lock"
# Compare-and-delete so a slow runner never deletes a successor's lock.
_UNLOCK_SCRIPT = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('del', KEYS[1]) else return 0 end"
)


def prune_versions(versions: list[dict]) -> list[dict]:
    """Bound version history: autosaves first, then oldest overall."""
    versions = list(versions)
    autosaves = [v for v in versions if v.get("is_autosave")]
    if len(autosaves) > MAX_AUTOSAVES:
        drop = {v.get("version_id") for v in autosaves[: len(autosaves) - MAX_AUTOSAVES]}
        versions = [v for v in versions if v.get("version_id") not in drop]
    if len(versions) > MAX_TOTAL_VERSIONS:
        excess = len(versions) - MAX_TOTAL_VERSIONS
        # Prefer dropping remaining autosaves (oldest first), then manual.
        drop_ids: list = []
        for v in versions:
            if len(drop_ids) >= excess:
                break
            if v.get("is_autosave"):
                drop_ids.append(v.get("version_id"))
        for v in versions:
            if len(drop_ids) >= excess:
                break
            if v.get("version_id") not in drop_ids:
                drop_ids.append(v.get("version_id"))
        drop = set(drop_ids)
        versions = [v for v in versions if v.get("version_id") not in drop]
    return versions


class AutosaveService:
    """Background service that auto-snapshots recently-changed timelines."""

    def __init__(self, interval_seconds: int = 300, batch_limit: int = DEFAULT_BATCH_LIMIT):
        self.interval = interval_seconds
        self.batch_limit = max(1, batch_limit)
        self._task: asyncio.Task | None = None
        self._running = False
        # First run covers the last interval; later runs cover since the
        # last successful run, so a delayed/skipped run loses nothing.
        self._watermark = datetime.now(UTC) - timedelta(seconds=interval_seconds)

    async def _autosave_loop(self) -> None:
        engine = create_async_engine(settings.DATABASE_URL, echo=False)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            while self._running:
                await asyncio.sleep(self.interval)
                if not self._running:
                    break
                try:
                    await self._run_autosave(session_factory)
                except Exception as exc:
                    logger.error("Autosave loop error: %s", exc)
        finally:
            await engine.dispose()

    async def run_once(self, session_factory=None) -> int:
        """Run one autosave pass (Celery beat entrypoint). Returns saved count."""
        if session_factory is not None:
            return await self._run_autosave(session_factory)
        engine = create_async_engine(settings.DATABASE_URL, echo=False)
        try:
            factory = async_sessionmaker(engine, expire_on_commit=False)
            return await self._run_autosave(factory)
        finally:
            await engine.dispose()

    async def _acquire_lock(self) -> tuple[bool, str | None, object | None]:
        """Return (acquired, token, redis_client). See module docstring."""
        token = str(uuid4())
        try:
            import redis.asyncio as redis_asyncio

            client = redis_asyncio.from_url(
                settings.REDIS_URL,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=0.5,
                socket_timeout=1.0,
            )
            # Lock TTL comfortably exceeds one bounded pass; expiry is the
            # crash-recovery path (next run simply re-acquires).
            acquired = await client.set(
                _LOCK_KEY, token, nx=True, ex=max(60, self.interval)
            )
            if not acquired:
                await client.aclose()
                return False, None, None
            return True, token, client
        except Exception as exc:
            if settings.ENVIRONMENT.strip().lower() in {"production", "prod"}:
                logger.warning("Autosave skipped: lock backend unavailable (%s)", exc)
                return False, None, None
            logger.debug("Autosave lock unavailable outside production: %s", exc)
            return True, None, None

    async def _release_lock(self, token: str | None, client) -> None:
        if client is None or token is None:
            return
        try:
            await client.eval(_UNLOCK_SCRIPT, 1, _LOCK_KEY, token)
        except Exception:
            logger.debug("Autosave lock release failed; TTL will expire it")
        finally:
            await client.aclose()

    async def _run_autosave(self, session_factory) -> int:
        from app.models.phase4 import Timeline
        from app.models.project import Project

        acquired, token, client = await self._acquire_lock()
        if not acquired:
            return 0
        run_started = datetime.now(UTC)
        try:
            async with session_factory() as db:
                rows = (
                    await db.execute(
                        select(Timeline, Project)
                        .join(Project, Project.id == Timeline.project_id)
                        .where(
                            Timeline.updated_at > self._watermark,
                            Timeline.timeline_json.is_not(None),
                        )
                        .order_by(Timeline.updated_at.asc())
                        .limit(self.batch_limit)
                    )
                ).all()

                saved = 0
                for tl, project in rows:
                    if not tl.timeline_json:
                        continue
                    plain_desc, versions = unpack_project_versions(project.description)
                    # Dedupe: same content as this timeline's latest autosave
                    # (e.g. another runner already snapshotted it).
                    latest_autosave = next(
                        (
                            v
                            for v in reversed(versions)
                            if v.get("is_autosave")
                            and v.get("timeline_id") == str(tl.id)
                        ),
                        None,
                    )
                    if (
                        latest_autosave
                        and latest_autosave.get("timeline_snapshot_json") == tl.timeline_json
                    ):
                        continue

                    versions.append(
                        {
                            "version_id": str(uuid4()),
                            "version_number": len(versions) + 1,
                            "label": f"Autosave {run_started.strftime('%H:%M')}",
                            "timeline_id": str(tl.id),
                            "timeline_snapshot_json": tl.timeline_json,
                            "created_at": run_started.isoformat(),
                            "is_autosave": True,
                        }
                    )
                    project.description = pack_project_versions(
                        plain_desc, prune_versions(versions)
                    )
                    db.add(project)
                    saved += 1

                # Capture before commit/close: expired attrs are unreadable
                # once the session is gone.
                row_count = len(rows)
                last_seen = rows[-1][0].updated_at if rows else None
                if saved:
                    await db.commit()
                    logger.info("Autosave: snapshot saved for %d timeline(s)", saved)

            # Advance only after a successful pass. A full batch means more
            # rows may wait: resume from the last row seen, not from now.
            if row_count >= self.batch_limit and last_seen is not None:
                if last_seen.tzinfo is None:  # SQLite returns naive
                    last_seen = last_seen.replace(tzinfo=UTC)
                self._watermark = last_seen
            else:
                self._watermark = run_started
            return saved
        finally:
            await self._release_lock(token, client)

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
