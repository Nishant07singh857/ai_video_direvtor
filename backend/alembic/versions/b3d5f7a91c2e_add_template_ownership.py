"""Add ownership columns to video_templates (template-upload flow).

Revision ID: b3d5f7a91c2e
Revises: a7c9e1f04b2d

``created_by`` / ``project_id`` are nullable so legacy/system templates
keep working; they stay visible only when ``is_public``.  Plain
add_column/create_index DDL only, so the same migration runs on
PostgreSQL, SQLite, and in offline (--sql) mode.  SQLite cannot add a
foreign key via ALTER TABLE, so the FK constraints are only emitted on
PostgreSQL (matching how the model declares them there).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b3d5f7a91c2e"
down_revision: Union[str, None] = "a7c9e1f04b2d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES = [
    ("ix_video_templates_created_by", ["created_by"]),
    ("ix_video_templates_project_id", ["project_id"]),
]


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    op.add_column(
        "video_templates",
        sa.Column(
            "created_by",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="SET NULL") if is_pg else None,
            nullable=True,
        ),
    )
    op.add_column(
        "video_templates",
        sa.Column(
            "project_id",
            sa.UUID(),
            sa.ForeignKey("projects.id", ondelete="SET NULL") if is_pg else None,
            nullable=True,
        ),
    )
    for name, columns in _INDEXES:
        op.create_index(name, "video_templates", columns, unique=False)


def downgrade() -> None:
    for name, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name="video_templates")
    op.drop_column("video_templates", "project_id")
    op.drop_column("video_templates", "created_by")
