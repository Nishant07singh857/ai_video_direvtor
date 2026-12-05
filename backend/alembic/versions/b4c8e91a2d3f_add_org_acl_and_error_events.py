"""Add organization/team/collaborator ACL and error_events tables.

Revision ID: b4c8e91a2d3f
Revises: 9d5f4f5c3a21
Create Date: 2026-12-05
"""

from typing import Sequence, Union

from alembic import context, op
from sqlalchemy import inspect

from app.core.database import Base
import app.models  # noqa: F401 - register mapped tables


revision: str = "b4c8e91a2d3f"
down_revision: Union[str, None] = "9d5f4f5c3a21"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SYNC_TABLES = frozenset(
    {
        "error_events",
        "organizations",
        "organization_members",
        "teams",
        "project_collaborators",
    }
)


def upgrade() -> None:
    bind = op.get_bind()
    existing = set() if context.is_offline_mode() else set(inspect(bind).get_table_names())
    for table in Base.metadata.sorted_tables:
        if table.name in SYNC_TABLES and table.name not in existing:
            table.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(SYNC_TABLES) if context.is_offline_mode() else set(inspect(bind).get_table_names())
    for table in reversed(Base.metadata.sorted_tables):
        if table.name in SYNC_TABLES and table.name in existing:
            table.drop(bind=bind, checkfirst=True)
