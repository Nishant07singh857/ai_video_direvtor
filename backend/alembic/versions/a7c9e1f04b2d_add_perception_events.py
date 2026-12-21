"""Add perception_events (YOLO/OCR/Whisper grounded storyline evidence).

Revision ID: a7c9e1f04b2d
Revises: f6a7b8c9d0e1

Plain create_table/create_index DDL only, so the same migration runs on
PostgreSQL, SQLite, and in offline (--sql) mode.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7c9e1f04b2d"
down_revision: Union[str, None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES = [
    ("ix_perception_events_project_id", ["project_id"]),
    ("ix_perception_events_media_asset_id", ["media_asset_id"]),
    ("ix_perception_events_shot_id", ["shot_id"]),
    ("ix_perception_events_project_kind", ["project_id", "kind"]),
    ("ix_perception_events_media_kind", ["media_asset_id", "kind"]),
    ("ix_perception_events_project_time", ["project_id", "start_time"]),
]


def upgrade() -> None:
    op.create_table(
        "perception_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("media_asset_id", sa.UUID(), nullable=False),
        sa.Column("shot_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("bbox", sa.JSON(), nullable=True),
        sa.Column("start_time", sa.Float(), nullable=False),
        sa.Column("end_time", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("model_name", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('object_detection', 'ocr_text', 'transcript', 'dialogue')",
            name="ck_perception_events_kind",
        ),
        sa.CheckConstraint(
            "source IN ('yolo', 'ocr', 'whisper', 'manual')",
            name="ck_perception_events_source",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_perception_events_confidence",
        ),
        sa.CheckConstraint(
            "end_time >= start_time",
            name="ck_perception_events_time_range",
        ),
        sa.ForeignKeyConstraint(
            ["media_asset_id"], ["media_assets.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["shot_id"], ["video_shots.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for name, columns in _INDEXES:
        op.create_index(name, "perception_events", columns, unique=False)


def downgrade() -> None:
    for name, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name="perception_events")
    op.drop_table("perception_events")
