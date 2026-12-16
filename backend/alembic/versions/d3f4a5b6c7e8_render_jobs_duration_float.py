"""render_jobs.duration Integer -> Float (model drift fix).

Revision ID: d3f4a5b6c7e8
Revises: c1f2e3a4b5d6
Create Date: 2026-12-16

Gap 6.1: ``app/models/rendering.py`` declares ``duration: Float`` (seconds,
fractional) but revision 57d207bfe42c created it as ``sa.Integer()`` and no
later revision altered it, so ``alembic check`` reported drift and fractional
durations were truncated on Postgres.  Fixed with this NEW migration (old
DDL is never edited).  Integer -> Float/double precision is a widening,
data-safe cast on Postgres (the migration chain is Postgres-targeted).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d3f4a5b6c7e8"
down_revision: Union[str, None] = "c1f2e3a4b5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Plain alter_column (not batch mode): batch mode cannot run in offline
    # --sql mode on SQLite, and this chain is Postgres-targeted online.
    op.alter_column(
        "render_jobs",
        "duration",
        existing_type=sa.Integer(),
        type_=sa.Float(),
        existing_nullable=True,
        postgresql_using="duration::double precision",
    )


def downgrade() -> None:
    op.alter_column(
        "render_jobs",
        "duration",
        existing_type=sa.Float(),
        type_=sa.Integer(),
        existing_nullable=True,
        postgresql_using="duration::integer",
    )
