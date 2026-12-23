"""Composite indexes for hot list queries; drop duplicate indexes.

Load report (2026-12-23): projects list (user_id + ORDER BY created_at DESC)
and renders list (project_id + status + ORDER BY created_at DESC) used a
temp B-tree for ordering; media list had no ORDER BY (now added in the API)
and needs (project_id, created_at DESC). Render jobs also carried exact
duplicate single-column indexes (ix_render_jobs_project/_timeline/_preset
duplicating the *_id variants from index=True) plus single-column indexes
fully covered by the new composites' leading column.

ORM metadata declares these composites in __table_args__ (projects/media/
render_jobs) and the dropped index=True flags / duplicate Index(...)
declarations were removed, so `alembic check` reports no drift for them.

Revision ID: d4e5f6a7b8c9
Revises: c4e8a2f91d07

Plain create_index/drop_index DDL only, so the same migration runs on
PostgreSQL, SQLite, and in offline (--sql) mode.
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c4e8a2f91d07"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (index_name, table, [columns]) — sa.text for DESC ordering column.
ADD_INDEXES = [
    (
        "ix_projects_user_created",
        "projects",
        ["user_id", sa.text("created_at DESC")],
    ),
    (
        "ix_media_assets_project_created",
        "media_assets",
        ["project_id", sa.text("created_at DESC")],
    ),
    (
        "ix_render_jobs_project_status_created",
        "render_jobs",
        ["project_id", "status", sa.text("created_at DESC")],
    ),
]

# Exact duplicates (same single column as a *_id index) and indexes whose
# column is the leading column of a new composite (prefix-covered, incl.
# FK cascade lookups). (index_name, table, [columns]) for downgrade.
DROP_INDEXES = [
    ("ix_projects_user_id", "projects", ["user_id"]),
    ("ix_media_assets_project_id", "media_assets", ["project_id"]),
    ("ix_render_jobs_project_id", "render_jobs", ["project_id"]),
    ("ix_render_jobs_project", "render_jobs", ["project_id"]),
    ("ix_render_jobs_timeline", "render_jobs", ["timeline_id"]),
    ("ix_render_jobs_preset", "render_jobs", ["preset_id"]),
]


def _existing_index_names(table: str) -> set:
    return {ix["name"] for ix in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    if context.is_offline_mode():
        # No inspector offline; the full chain creates every dropped index,
        # so emit the DDL unconditionally.
        for name, table, cols in ADD_INDEXES:
            op.create_index(name, table, cols, unique=False)
        for name, table, _cols in DROP_INDEXES:
            op.drop_index(name, table_name=table)
        return
    for name, table, cols in ADD_INDEXES:
        if name not in _existing_index_names(table):
            op.create_index(name, table, cols, unique=False)
    for name, table, _cols in DROP_INDEXES:
        if name in _existing_index_names(table):
            op.drop_index(name, table_name=table)


def downgrade() -> None:
    if context.is_offline_mode():
        for name, table, cols in DROP_INDEXES:
            op.create_index(name, table, cols, unique=False)
        for name, table, _cols in reversed(ADD_INDEXES):
            op.drop_index(name, table_name=table)
        return
    for name, table, cols in DROP_INDEXES:
        if name not in _existing_index_names(table):
            op.create_index(name, table, cols, unique=False)
    for name, table, _cols in reversed(ADD_INDEXES):
        if name in _existing_index_names(table):
            op.drop_index(name, table_name=table)
