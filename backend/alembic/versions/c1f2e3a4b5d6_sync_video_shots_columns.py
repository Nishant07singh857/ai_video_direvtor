"""Sync missing video_shots columns (embedding, cinematic_type) with static DDL.

Revision ID: c1f2e3a4b5d6
Revises: e1a2b3c4d5f6 (inserted Gap 2 extension revision; originally b4c8e91a2d3f)
Create Date: 2026-12-05
"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy import inspect

try:
    from pgvector.sqlalchemy import Vector
except ImportError:
    Vector = sa.JSON


revision: str = "c1f2e3a4b5d6"
down_revision: Union[str, None] = "e1a2b3c4d5f6"  # Gap 2: pgvector extension revision inserted before this one; DDL unchanged
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CINEMATIC_ENUM = sa.Enum(
    "WIDE",
    "MEDIUM",
    "CLOSE_UP",
    "ESTABLISHING",
    "OVER_THE_SHOULDER",
    "B_ROLL",
    "INSERT",
    name="cinematictype",
)


def upgrade() -> None:
    bind = op.get_bind()
    existing_cols = (
        set()
        if context.is_offline_mode()
        else {col["name"] for col in inspect(bind).get_columns("video_shots")}
    )

    if not context.is_offline_mode() and bind.dialect.name == "postgresql":
        _CINEMATIC_ENUM.create(bind, checkfirst=True)

    if "embedding" not in existing_cols:
        op.add_column("video_shots", sa.Column("embedding", Vector(), nullable=True))

    if "cinematic_type" not in existing_cols:
        op.add_column("video_shots", sa.Column("cinematic_type", _CINEMATIC_ENUM, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    existing_cols = (
        {"embedding", "cinematic_type"}
        if context.is_offline_mode()
        else {col["name"] for col in inspect(bind).get_columns("video_shots")}
    )

    if "cinematic_type" in existing_cols:
        op.drop_column("video_shots", "cinematic_type")
    if "embedding" in existing_cols:
        op.drop_column("video_shots", "embedding")
    if not context.is_offline_mode() and bind.dialect.name == "postgresql":
        _CINEMATIC_ENUM.drop(bind, checkfirst=True)
