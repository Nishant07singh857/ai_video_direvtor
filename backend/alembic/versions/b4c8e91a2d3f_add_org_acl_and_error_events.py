"""Add organization/team/collaborator ACL and error_events tables.

Revision ID: b4c8e91a2d3f
Revises: 9d5f4f5c3a21
Create Date: 2026-12-05


FROZEN 2026-12-16 (Gap 6.2): explicit literal DDL generated once from the
models as of d472315.  This revision no longer imports app models or reads
live ``Base.metadata`` at runtime, so future model changes cannot alter
what this old revision creates.  Table/column/index definitions below
reproduce exactly the schema the previous metadata-driven version created
(verified by fresh-SQLite upgrade schema diff, see FIX_REPORT.md).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision: str = "b4c8e91a2d3f"
down_revision: Union[str, None] = "9d5f4f5c3a21"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ['error_events', 'organization_members', 'organizations', 'project_collaborators', 'teams']


def upgrade() -> None:
    bind = op.get_bind()
    existing = set() if context.is_offline_mode() else set(inspect(bind).get_table_names())
    # Tables are created in FK order; each is skipped if it already exists
    # (pre-existing create_all databases), matching the old checkfirst=True.
    _create_all(existing)


def _create_all(existing) -> None:
    if 'organizations' not in existing:
        op.create_table('organizations',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('slug', sa.String(length=128), nullable=False),
            sa.Column('owner_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_organizations_owner_id', 'organizations', ['owner_id'], unique=False)
        op.create_index('ix_organizations_slug', 'organizations', ['slug'], unique=True)
    if 'error_events' not in existing:
        op.create_table('error_events',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('event_type', sa.Enum('RENDER_FAILURE', 'FFMPEG_ERROR', 'USER_CORRECTION', 'API_ERROR', name='error_event_type'), nullable=False),
            sa.Column('error_message', sa.Text(), nullable=False),
            sa.Column('context_json', sa.JSON(), nullable=False),
            sa.Column('suggested_fix', sa.Text(), nullable=True),
            sa.Column('resolved', sa.Boolean(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_error_events_event_type', 'error_events', ['event_type'], unique=False)
        op.create_index('ix_error_events_project_id', 'error_events', ['project_id'], unique=False)
    if 'organization_members' not in existing:
        op.create_table('organization_members',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('organization_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('role', sa.String(length=32), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('organization_id', 'user_id'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_organization_members_user_id', 'organization_members', ['user_id'], unique=False)
        op.create_index('ix_organization_members_organization_id', 'organization_members', ['organization_id'], unique=False)
    if 'project_collaborators' not in existing:
        op.create_table('project_collaborators',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('role', sa.String(length=32), nullable=False),
            sa.Column('invited_by', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
            sa.UniqueConstraint('project_id', 'user_id'),
            sa.ForeignKeyConstraint(['invited_by'], ['users.id'], ondelete='SET NULL'),
        )
        op.create_index('ix_project_collaborators_project_id', 'project_collaborators', ['project_id'], unique=False)
        op.create_index('ix_project_collaborators_user_id', 'project_collaborators', ['user_id'], unique=False)
    if 'teams' not in existing:
        op.create_table('teams',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('organization_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_teams_organization_id', 'teams', ['organization_id'], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(_TABLES) if context.is_offline_mode() else set(inspect(bind).get_table_names())
    _drop_all(existing)
    sa.Enum(name='error_event_type').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]


def _drop_all(existing) -> None:
    if 'teams' in existing:
        op.drop_index('ix_teams_organization_id', table_name='teams')
        op.drop_table('teams')
    if 'project_collaborators' in existing:
        op.drop_index('ix_project_collaborators_project_id', table_name='project_collaborators')
        op.drop_index('ix_project_collaborators_user_id', table_name='project_collaborators')
        op.drop_table('project_collaborators')
    if 'organization_members' in existing:
        op.drop_index('ix_organization_members_user_id', table_name='organization_members')
        op.drop_index('ix_organization_members_organization_id', table_name='organization_members')
        op.drop_table('organization_members')
    if 'error_events' in existing:
        op.drop_index('ix_error_events_event_type', table_name='error_events')
        op.drop_index('ix_error_events_project_id', table_name='error_events')
        op.drop_table('error_events')
    if 'organizations' in existing:
        op.drop_index('ix_organizations_owner_id', table_name='organizations')
        op.drop_index('ix_organizations_slug', table_name='organizations')
        op.drop_table('organizations')
