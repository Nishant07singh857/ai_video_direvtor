"""
ContentCalendarService — manages publishing schedule for video content.

Entries are persisted in ``content_calendar_entries`` (previously process
memory, lost on restart) and scoped to their owner: every operation
requires owner_id and entries owned by another user are invisible.
"""
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, List, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content_calendar import (
    CALENDAR_PLATFORMS,
    CALENDAR_STATUSES,
    ContentCalendarEntry,
)

logger = logging.getLogger(__name__)

PLATFORMS = list(CALENDAR_PLATFORMS)
STATUSES = list(CALENDAR_STATUSES)

# Backwards-compatible alias: entries are now ORM rows with to_dict().
CalendarEntry = ContentCalendarEntry


def _parse_date(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _as_uuid(value: Any) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


class ContentCalendarService:
    """DB-backed, owner-scoped calendar. Stateless: safe to re-instantiate."""

    @staticmethod
    def _validate(platform: Optional[str] = None, status: Optional[str] = None,
                  scheduled_date: Any = None) -> None:
        if platform is not None and platform not in PLATFORMS:
            raise ValueError(f"Unknown platform '{platform}'. Valid: {PLATFORMS}")
        if status is not None and status not in STATUSES:
            raise ValueError(f"Unknown status '{status}'. Valid: {STATUSES}")
        if scheduled_date is not None:
            try:
                _parse_date(scheduled_date)
            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"scheduled_date must be ISO format, got '{scheduled_date}'"
                ) from exc

    async def create_entry(self, db: AsyncSession, project_id: Any, title: str,
                           platform: str, scheduled_date: Any,
                           description: str = '', tags: Optional[List[str]] = None,
                           owner_id: Any = '') -> ContentCalendarEntry:
        self._validate(platform=platform, scheduled_date=scheduled_date)
        owner_uuid = _as_uuid(owner_id)
        project_uuid = _as_uuid(project_id)
        if owner_uuid is None or project_uuid is None:
            raise ValueError("owner_id and project_id must be UUIDs")
        entry = ContentCalendarEntry(
            owner_id=owner_uuid,
            project_id=project_uuid,
            title=title,
            platform=platform,
            scheduled_date=_parse_date(scheduled_date),
            status='draft',
            description=description or '',
            tags=list(tags or []),
        )
        db.add(entry)
        await db.commit()
        await db.refresh(entry)
        return entry

    async def _owned(self, db: AsyncSession, entry_id: Any,
                     owner_id: Any) -> Optional[ContentCalendarEntry]:
        entry_uuid = _as_uuid(entry_id)
        owner_uuid = _as_uuid(owner_id)
        if entry_uuid is None or owner_uuid is None:
            return None
        return (await db.execute(
            select(ContentCalendarEntry).where(
                ContentCalendarEntry.id == entry_uuid,
                ContentCalendarEntry.owner_id == owner_uuid,
            )
        )).scalar_one_or_none()

    async def update_entry(self, db: AsyncSession, entry_id: Any,
                           owner_id: Any = '', **kwargs
                           ) -> Optional[ContentCalendarEntry]:
        entry = await self._owned(db, entry_id, owner_id)
        if not entry:
            return None
        allowed = {'title', 'platform', 'scheduled_date', 'status',
                   'description', 'tags'}
        updates = {k: v for k, v in kwargs.items()
                   if k in allowed and v is not None}
        self._validate(platform=updates.get('platform'),
                       status=updates.get('status'),
                       scheduled_date=updates.get('scheduled_date'))
        if 'scheduled_date' in updates:
            updates['scheduled_date'] = _parse_date(updates['scheduled_date'])
        if 'tags' in updates:
            updates['tags'] = list(updates['tags'])
        for key, val in updates.items():
            setattr(entry, key, val)
        await db.commit()
        await db.refresh(entry)
        return entry

    async def delete_entry(self, db: AsyncSession, entry_id: Any,
                           owner_id: Any = '') -> bool:
        entry = await self._owned(db, entry_id, owner_id)
        if entry is None:
            return False
        await db.delete(entry)
        await db.commit()
        return True

    async def get_entry(self, db: AsyncSession, entry_id: Any,
                        owner_id: Any = '') -> Optional[ContentCalendarEntry]:
        return await self._owned(db, entry_id, owner_id)

    async def list_entries(self, db: AsyncSession,
                           project_id: Optional[Any] = None,
                           platform: Optional[str] = None,
                           status: Optional[str] = None,
                           owner_id: Any = '') -> List[ContentCalendarEntry]:
        owner_uuid = _as_uuid(owner_id)
        if owner_uuid is None:
            return []
        stmt = select(ContentCalendarEntry).where(
            ContentCalendarEntry.owner_id == owner_uuid
        )
        if project_id:
            project_uuid = _as_uuid(project_id)
            if project_uuid is None:
                return []
            stmt = stmt.where(ContentCalendarEntry.project_id == project_uuid)
        if platform:
            stmt = stmt.where(ContentCalendarEntry.platform == platform)
        if status:
            stmt = stmt.where(ContentCalendarEntry.status == status)
        stmt = stmt.order_by(ContentCalendarEntry.scheduled_date)
        return list((await db.execute(stmt)).scalars().all())

    async def get_upcoming(self, db: AsyncSession, days: int = 7,
                           owner_id: Any = '') -> List[ContentCalendarEntry]:
        owner_uuid = _as_uuid(owner_id)
        if owner_uuid is None:
            return []
        now = datetime.now(UTC)
        cutoff = now + timedelta(days=days)
        stmt = (
            select(ContentCalendarEntry)
            .where(
                ContentCalendarEntry.owner_id == owner_uuid,
                ContentCalendarEntry.scheduled_date >= now,
                ContentCalendarEntry.scheduled_date <= cutoff,
            )
            .order_by(ContentCalendarEntry.scheduled_date)
        )
        return list((await db.execute(stmt)).scalars().all())

    def get_platforms(self) -> List[str]:
        return list(PLATFORMS)


_svc: Optional[ContentCalendarService] = None


def get_content_calendar_service() -> ContentCalendarService:
    global _svc
    if _svc is None:
        _svc = ContentCalendarService()
    return _svc
