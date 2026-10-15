import uuid
import enum
from datetime import datetime, UTC
from typing import Optional, Dict, Any

from sqlalchemy import DateTime, ForeignKey, Text, Boolean, JSON, Enum as SQLEnum, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ErrorEventType(str, enum.Enum):
    RENDER_FAILURE = "render_failure"
    FFMPEG_ERROR = "ffmpeg_error"
    USER_CORRECTION = "user_correction"
    API_ERROR = "api_error"


class ErrorEvent(Base):
    __tablename__ = "error_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    event_type: Mapped[ErrorEventType] = mapped_column(
        SQLEnum(ErrorEventType, name="error_event_type"), nullable=False, index=True
    )
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    context_json: Mapped[Dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    suggested_fix: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    project: Mapped[Optional["Project"]] = relationship("Project")
