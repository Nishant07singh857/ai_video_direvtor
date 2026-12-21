"""Content calendar entries: owner-scoped publishing schedule, persisted.

Previously held in process memory (lost on restart); rows are now stored
in ``content_calendar_entries`` and every query is scoped to ``owner_id``
so another user's entries are invisible.
"""

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.user import User

CALENDAR_PLATFORMS = (
    "youtube",
    "instagram",
    "tiktok",
    "twitter",
    "linkedin",
    "facebook",
)
CALENDAR_STATUSES = ("draft", "scheduled", "published", "cancelled")


class ContentCalendarEntry(Base):
    __tablename__ = "content_calendar_entries"
    __table_args__ = (
        CheckConstraint(
            "platform IN ('youtube', 'instagram', 'tiktok', 'twitter', "
            "'linkedin', 'facebook')",
            name="ck_content_calendar_entries_platform",
        ),
        CheckConstraint(
            "status IN ('draft', 'scheduled', 'published', 'cancelled')",
            name="ck_content_calendar_entries_status",
        ),
        Index(
            "ix_content_calendar_entries_owner_scheduled",
            "owner_id",
            "scheduled_date",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    platform: Mapped[str] = mapped_column(
        String(50), nullable=False, default="youtube"
    )
    scheduled_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="draft"
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    owner: Mapped["User"] = relationship("User")
    project: Mapped["Project"] = relationship("Project")

    def to_dict(self) -> dict[str, Any]:
        scheduled: Optional[datetime] = self.scheduled_date
        if scheduled is not None and scheduled.tzinfo is None:
            # SQLite drops tzinfo; values are stored as UTC.
            scheduled = scheduled.replace(tzinfo=UTC)
        return {
            "id": str(self.id),
            "project_id": str(self.project_id),
            "title": self.title,
            "platform": self.platform,
            "scheduled_date": scheduled.isoformat() if scheduled else None,
            "status": self.status,
            "description": self.description or "",
            "tags": list(self.tags or []),
        }
