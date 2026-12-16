"""Create the pgvector extension BEFORE c1f2e3a4b5d6 adds the Vector column.

Revision ID: e1a2b3c4d5f6
Revises: b4c8e91a2d3f
Create Date: 2026-12-16

Gap 2: c1f2e3a4b5d6 adds ``video_shots.embedding`` as pgvector ``Vector()``
but nothing created the extension and prod ran plain ``postgres:16-alpine``,
so a fresh production database failed at that revision.  A new migration
AFTER c1f2e3a4b5d6 would be too late on a fresh database (c1f2 runs first
and fails), so this revision is inserted into the chain between
b4c8e91a2d3f and c1f2e3a4b5d6; only c1f2's ``down_revision`` pointer
changed, its DDL is untouched (migration immutability).  Databases already
stamped at/after c1f2 necessarily already have the extension (or are
SQLite, where this is a no-op), so skipping this revision there is safe.
Requires a pgvector-capable server image (pgvector/pgvector:pg16 in both
compose files).
"""

from typing import Sequence, Union

from alembic import context, op

revision: str = "e1a2b3c4d5f6"
down_revision: Union[str, None] = "b4c8e91a2d3f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Guarded: SQLite (tests) has no extensions and must not fail.
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql" and not context.is_offline_mode():
        # Only safe once c1f2e3a4b5d6 (the Vector column) is downgraded,
        # which chain order guarantees.
        op.execute("DROP EXTENSION IF EXISTS vector")
