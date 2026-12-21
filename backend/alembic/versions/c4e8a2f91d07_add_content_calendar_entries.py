"""Add content_calendar_entries (persisted, owner-scoped calendar).

Revision ID: c4e8a2f91d07
Revises: b3d5f7a91c2e

Plain create_table/create_index DDL only, so the same migration runs on
PostgreSQL, SQLite, and in offline (--sql) mode.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4e8a2f91d07"
down_revision: Union[str, None] = "b3d5f7a91c2e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES = [
    ("ix_content_calendar_entries_owner_id", ["owner_id"]),
    ("ix_content_calendar_entries_project_id", ["project_id"]),
    (
        "ix_content_calendar_entries_owner_scheduled",
        ["owner_id", "scheduled_date"],
    ),
]


def upgrade() -> None:
    op.create_table(
        "content_calendar_entries",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("platform", sa.String(length=50), nullable=False),
        sa.Column("scheduled_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "platform IN ('youtube', 'instagram', 'tiktok', 'twitter', "
            "'linkedin', 'facebook')",
            name="ck_content_calendar_entries_platform",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'scheduled', 'published', 'cancelled')",
            name="ck_content_calendar_entries_status",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for name, columns in _INDEXES:
        op.create_index(name, "content_calendar_entries", columns, unique=False)


def downgrade() -> None:
    for name, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name="content_calendar_entries")
    op.drop_table("content_calendar_entries")
