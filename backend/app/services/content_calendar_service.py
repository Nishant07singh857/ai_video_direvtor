"""
ContentCalendarService — manages publishing schedule for video content.
Stores calendar entries in DB via project description field (CALENDAR_JSON: prefix).
"""
import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)


class CalendarEntry:
    def __init__(self, id: str, project_id: str, title: str, platform: str,
                 scheduled_date: str, status: str = 'draft',
                 description: str = '', tags: List[str] = None):
        self.id = id
        self.project_id = project_id
        self.title = title
        self.platform = platform
        self.scheduled_date = scheduled_date
        self.status = status  # draft, scheduled, published, cancelled
        self.description = description
        self.tags = tags or []

    def to_dict(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'project_id': self.project_id,
            'title': self.title,
            'platform': self.platform,
            'scheduled_date': self.scheduled_date,
            'status': self.status,
            'description': self.description,
            'tags': self.tags,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> 'CalendarEntry':
        return cls(
            id=d.get('id', str(uuid.uuid4())),
            project_id=d.get('project_id', ''),
            title=d.get('title', ''),
            platform=d.get('platform', 'youtube'),
            scheduled_date=d.get('scheduled_date', ''),
            status=d.get('status', 'draft'),
            description=d.get('description', ''),
            tags=d.get('tags', []),
        )


class ContentCalendarService:
    """In-memory calendar with JSON persistence."""
    
    def __init__(self):
        self._entries: Dict[str, CalendarEntry] = {}

    def create_entry(self, project_id: str, title: str, platform: str,
                     scheduled_date: str, description: str = '',
                     tags: List[str] = None) -> CalendarEntry:
        entry = CalendarEntry(
            id=str(uuid.uuid4()),
            project_id=project_id,
            title=title,
            platform=platform,
            scheduled_date=scheduled_date,
            status='draft',
            description=description,
            tags=tags or [],
        )
        self._entries[entry.id] = entry
        return entry

    def update_entry(self, entry_id: str, **kwargs) -> Optional[CalendarEntry]:
        entry = self._entries.get(entry_id)
        if not entry:
            return None
        for key, val in kwargs.items():
            if hasattr(entry, key) and val is not None:
                setattr(entry, key, val)
        return entry

    def delete_entry(self, entry_id: str) -> bool:
        return self._entries.pop(entry_id, None) is not None

    def get_entry(self, entry_id: str) -> Optional[CalendarEntry]:
        return self._entries.get(entry_id)

    def list_entries(self, project_id: Optional[str] = None,
                     platform: Optional[str] = None,
                     status: Optional[str] = None) -> List[CalendarEntry]:
        entries = list(self._entries.values())
        if project_id:
            entries = [e for e in entries if e.project_id == project_id]
        if platform:
            entries = [e for e in entries if e.platform == platform]
        if status:
            entries = [e for e in entries if e.status == status]
        return sorted(entries, key=lambda e: e.scheduled_date)

    def get_upcoming(self, days: int = 7) -> List[CalendarEntry]:
        now = datetime.utcnow()
        cutoff = now + timedelta(days=days)
        results = []
        for e in self._entries.values():
            try:
                dt = datetime.fromisoformat(e.scheduled_date)
                if now <= dt <= cutoff:
                    results.append(e)
            except (ValueError, TypeError):
                continue
        return sorted(results, key=lambda e: e.scheduled_date)

    def get_platforms(self) -> List[str]:
        return ['youtube', 'instagram', 'tiktok', 'twitter', 'linkedin', 'facebook']


_svc: Optional[ContentCalendarService] = None
def get_content_calendar_service() -> ContentCalendarService:
    global _svc
    if _svc is None:
        _svc = ContentCalendarService()
    return _svc
