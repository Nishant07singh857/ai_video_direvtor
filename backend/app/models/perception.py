"""Perception events: grounded, timestamped observations of a project's media.

Rows are produced only by an explicit, opt-in perception run (YOLO object
detection / OCR / Whisper transcription) or entered manually.  Nothing here
is fabricated: ``source`` and ``model_name`` record exactly what produced
each event so downstream storyline generation can cite real evidence.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    JSON,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.analysis import VideoShot
    from app.models.media import MediaAsset
    from app.models.project import Project

# ``kind`` / ``source`` are plain strings (not DB enums) so new detectors can
# be added without a migration; the check constraints below pin the values
# this codebase currently produces.
PERCEPTION_KINDS = ("object_detection", "ocr_text", "transcript", "dialogue")
PERCEPTION_SOURCES = ("yolo", "ocr", "whisper", "manual")


class PerceptionEvent(Base):
    __tablename__ = "perception_events"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('object_detection', 'ocr_text', 'transcript', 'dialogue')",
            name="ck_perception_events_kind",
        ),
        CheckConstraint(
            "source IN ('yolo', 'ocr', 'whisper', 'manual')",
            name="ck_perception_events_source",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_perception_events_confidence",
        ),
        CheckConstraint(
            "end_time >= start_time",
            name="ck_perception_events_time_range",
        ),
        Index("ix_perception_events_project_kind", "project_id", "kind"),
        Index("ix_perception_events_media_kind", "media_asset_id", "kind"),
        Index("ix_perception_events_project_time", "project_id", "start_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("media_assets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shot_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("video_shots.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # object_detection | ocr_text | transcript | dialogue
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    # Object class ("person"), OCR snippet label, or speaker/language tag.
    label: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # OCR text / transcript line; NULL for pure object detections.
    text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Normalized {"x_min","y_min","x_max","y_max"} in 0..1 frame coordinates,
    # or NULL when the detector reports no box (e.g. tesseract text, speech).
    bbox: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    # yolo | ocr | whisper | manual
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    model_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    project: Mapped["Project"] = relationship("Project")  # noqa: F821
    media_asset: Mapped["MediaAsset"] = relationship("MediaAsset")  # noqa: F821
    shot: Mapped[Optional["VideoShot"]] = relationship("VideoShot")  # noqa: F821
