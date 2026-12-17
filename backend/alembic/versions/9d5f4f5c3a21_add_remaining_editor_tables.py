"""Add the editor, collaboration, review, and template tables.

Revision ID: 9d5f4f5c3a21
Revises: 57d207bfe42c
Create Date: 2026-09-29

The first production migrations covered authentication, media analysis,
AI-director timelines, and rendering. This revision brings the remaining
mapped editor tables into the migration chain.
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

revision: str = "9d5f4f5c3a21"
down_revision: Union[str, None] = "57d207bfe42c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ['ai_error_events', 'characters', 'clip_compositing', 'collaborator_cursors', 'color_adjustments', 'dialogue_lines', 'edit_operations', 'editor_decision_patterns', 'effects', 'error_to_learning_pipeline', 'graphics_layers', 'image_on_timeline', 'media_asset_tags', 'media_bin_assets', 'media_bins', 'media_markers', 'media_tags', 'model_registry', 'multicam_angles', 'multicam_sequences', 'notifications', 'project_locks', 'proxy_media', 'render_cache', 'review_comments', 'review_links', 'scenes', 'screenplays', 'style_clones', 'takes', 'user_preferences', 'video_templates']


def upgrade() -> None:
    bind = op.get_bind()
    existing = set() if context.is_offline_mode() else set(inspect(bind).get_table_names())
    # Tables are created in FK order; each is skipped if it already exists
    # (pre-existing create_all databases), matching the old checkfirst=True.
    _create_all(existing)


def _create_all(existing) -> None:
    if 'media_tags' not in existing:
        op.create_table('media_tags',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.UniqueConstraint('name'),
            sa.PrimaryKeyConstraint('id'),
        )
    if 'model_registry' not in existing:
        op.create_table('model_registry',
            sa.Column('model_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('model_type', sa.String(length=100), nullable=False),
            sa.Column('version', sa.String(length=50), nullable=False),
            sa.Column('dataset_version', sa.String(length=100), nullable=True),
            sa.Column('training_run_id', sa.String(length=255), nullable=True),
            sa.Column('metrics', sa.JSON(), nullable=True),
            sa.Column('status', sa.Enum('TRAINING', 'EVALUATING', 'SHADOW', 'PRODUCTION', 'RETIRED', 'FAILED', name='modelstatus'), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('deployed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('rollback_version', sa.String(length=50), nullable=True),
            sa.PrimaryKeyConstraint('model_id'),
        )
    if 'notifications' not in existing:
        op.create_table('notifications',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('message', sa.Text(), nullable=False),
            sa.Column('is_read', sa.Boolean(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_notifications_user_id', 'notifications', ['user_id'], unique=False)
    if 'user_preferences' not in existing:
        op.create_table('user_preferences',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('preferred_pacing', sa.Float(), nullable=False),
            sa.Column('preferred_style', sa.String(length=100), nullable=False),
            sa.Column('advanced_preferences', postgresql.JSONB(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_user_preferences_user_id', 'user_preferences', ['user_id'], unique=True)
    if 'ai_error_events' not in existing:
        op.create_table('ai_error_events',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('ai_run_id', sa.String(length=255), nullable=True),
            sa.Column('operation_id', sa.String(length=255), nullable=True),
            sa.Column('timeline_id', sa.String(length=255), nullable=True),
            sa.Column('timeline_version_id', sa.String(length=255), nullable=True),
            sa.Column('error_type', sa.String(length=255), nullable=False),
            sa.Column('error_category', sa.String(length=100), nullable=False),
            sa.Column('severity', sa.Enum('INFO', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL', name='errorseverity'), nullable=True),
            sa.Column('input_context', sa.JSON(), nullable=True),
            sa.Column('ai_action', sa.JSON(), nullable=True),
            sa.Column('expected_result', sa.JSON(), nullable=True),
            sa.Column('actual_result', sa.JSON(), nullable=True),
            sa.Column('source_context', sa.JSON(), nullable=True),
            sa.Column('metadata', sa.JSON(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_ai_error_events_project_id', 'ai_error_events', ['project_id'], unique=False)
        op.create_index('ix_ai_error_events_user_id', 'ai_error_events', ['user_id'], unique=False)
    if 'editor_decision_patterns' not in existing:
        op.create_table('editor_decision_patterns',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('context_type', sa.String(length=50), nullable=False),
            sa.Column('decision_type', sa.String(length=50), nullable=False),
            sa.Column('pattern_data', postgresql.JSONB(), nullable=False),
            sa.Column('frequency', sa.Integer(), nullable=False),
            sa.Column('confidence_score', sa.Float(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        )
        op.create_index('ix_editor_decision_patterns_project_id', 'editor_decision_patterns', ['project_id'], unique=False)
        op.create_index('ix_editor_decision_patterns_user_id', 'editor_decision_patterns', ['user_id'], unique=False)
    if 'media_bins' not in existing:
        op.create_table('media_bins',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('parent_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['parent_id'], ['media_bins.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_media_bins_project_id', 'media_bins', ['project_id'], unique=False)
        op.create_index('ix_media_bins_parent_id', 'media_bins', ['parent_id'], unique=False)
    if 'multicam_sequences' not in existing:
        op.create_table('multicam_sequences',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('sync_method', sa.Enum('AUDIO', 'AUDIO_SYNC', 'TIMECODE', 'IN_POINT', 'OUT_POINT', 'MARKER', 'MANUAL', name='syncmethod'), nullable=False),
            sa.Column('active_angle_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('audio_source_angle_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('cuts', sa.JSON(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            *([] if op.get_bind().dialect.name == 'postgresql' else [
                sa.ForeignKeyConstraint(['active_angle_id'], ['multicam_angles.id'], ondelete='SET NULL'),
                sa.ForeignKeyConstraint(['audio_source_angle_id'], ['multicam_angles.id'], ondelete='SET NULL'),
            ]),
        )
        op.create_index('ix_multicam_sequences_project_id', 'multicam_sequences', ['project_id'], unique=False)
        op.create_index('ix_multicam_sequences_active_angle_id', 'multicam_sequences', ['active_angle_id'], unique=False)
        op.create_index('ix_multicam_sequences_audio_source_angle_id', 'multicam_sequences', ['audio_source_angle_id'], unique=False)
    if 'review_comments' not in existing:
        op.create_table('review_comments',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('timestamp', sa.Float(), nullable=True),
            sa.Column('text', sa.Text(), nullable=False),
            sa.Column('x_coord', sa.Float(), nullable=True),
            sa.Column('y_coord', sa.Float(), nullable=True),
            sa.Column('status', sa.Enum('PENDING', 'APPROVED', 'REJECTED', 'NEEDS_REVISION', name='review_status'), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_review_comments_user_id', 'review_comments', ['user_id'], unique=False)
        op.create_index('ix_review_comments_project_id', 'review_comments', ['project_id'], unique=False)
    if 'review_links' not in existing:
        op.create_table('review_links',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('password_hash', sa.String(length=255), nullable=True),
            sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_review_links_project_id', 'review_links', ['project_id'], unique=False)
    if 'screenplays' not in existing:
        op.create_table('screenplays',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('title', sa.String(length=255), nullable=False),
            sa.Column('author', sa.String(length=255), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_screenplays_project_id', 'screenplays', ['project_id'], unique=False)
    if 'characters' not in existing:
        op.create_table('characters',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('screenplay_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['screenplay_id'], ['screenplays.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_characters_screenplay_id', 'characters', ['screenplay_id'], unique=False)
    if 'error_to_learning_pipeline' not in existing:
        op.create_table('error_to_learning_pipeline',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('error_event_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('original_decision', sa.JSON(), nullable=False),
            sa.Column('user_correction', sa.JSON(), nullable=False),
            sa.Column('root_cause_analysis', sa.JSON(), nullable=True),
            sa.Column('status', sa.Enum('PENDING', 'ANALYZING', 'LEARNED', 'IGNORED', name='pipelinestatus'), nullable=True),
            sa.Column('applied_to_model_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(['error_event_id'], ['ai_error_events.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['applied_to_model_id'], ['model_registry.model_id'], ondelete='SET NULL'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_error_to_learning_pipeline_error_event_id', 'error_to_learning_pipeline', ['error_event_id'], unique=False)
        op.create_index('ix_error_to_learning_pipeline_applied_to_model_id', 'error_to_learning_pipeline', ['applied_to_model_id'], unique=False)
    if 'media_asset_tags' not in existing:
        op.create_table('media_asset_tags',
            sa.Column('asset_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('tag_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['tag_id'], ['media_tags.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('asset_id', 'tag_id'),
            sa.ForeignKeyConstraint(['asset_id'], ['media_assets.id'], ondelete='CASCADE'),
        )
    if 'media_bin_assets' not in existing:
        op.create_table('media_bin_assets',
            sa.Column('bin_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('asset_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['asset_id'], ['media_assets.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['bin_id'], ['media_bins.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('bin_id', 'asset_id'),
        )
    if 'media_markers' not in existing:
        op.create_table('media_markers',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('asset_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timestamp', sa.Float(), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('color', sa.String(length=50), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['asset_id'], ['media_assets.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_media_markers_asset_id', 'media_markers', ['asset_id'], unique=False)
    if 'multicam_angles' not in existing:
        op.create_table('multicam_angles',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('sequence_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('media_asset_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('camera_name', sa.String(length=255), nullable=True),
            sa.Column('offset_seconds', sa.Float(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['sequence_id'], ['multicam_sequences.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['media_asset_id'], ['media_assets.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_multicam_angles_sequence_id', 'multicam_angles', ['sequence_id'], unique=False)
        op.create_index('ix_multicam_angles_media_asset_id', 'multicam_angles', ['media_asset_id'], unique=False)
    if 'multicam_sequences' not in existing and op.get_bind().dialect.name == 'postgresql':
        # Circular FK (sequences <-> angles): add angle FKs only after
        # multicam_angles exists; Postgres rejects forward references.
        op.create_foreign_key(
            'fk_multicam_sequences_active_angle_id',
            'multicam_sequences', 'multicam_angles',
            ['active_angle_id'], ['id'], ondelete='SET NULL',
        )
        op.create_foreign_key(
            'fk_multicam_sequences_audio_source_angle_id',
            'multicam_sequences', 'multicam_angles',
            ['audio_source_angle_id'], ['id'], ondelete='SET NULL',
        )
    if 'proxy_media' not in existing:
        op.create_table('proxy_media',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('media_asset_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('storage_key', sa.String(length=500), nullable=False),
            sa.Column('resolution', sa.String(length=20), nullable=False),
            sa.Column('status', sa.Enum('QUEUED', 'PROCESSING', 'READY', 'FAILED', name='proxystatus'), nullable=False),
            sa.Column('file_size', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['media_asset_id'], ['media_assets.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_proxy_media_asset', 'proxy_media', ['media_asset_id'], unique=False)
        op.create_index('ix_proxy_media_media_asset_id', 'proxy_media', ['media_asset_id'], unique=False)
        op.create_index('ix_proxy_media_status', 'proxy_media', ['status'], unique=False)
    if 'scenes' not in existing:
        op.create_table('scenes',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('screenplay_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('scene_number', sa.String(length=50), nullable=False),
            sa.Column('setting', sa.String(length=50), nullable=True),
            sa.Column('location', sa.String(length=255), nullable=True),
            sa.Column('time_of_day', sa.String(length=50), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['screenplay_id'], ['screenplays.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_scenes_screenplay_id', 'scenes', ['screenplay_id'], unique=False)
    if 'style_clones' not in existing:
        op.create_table('style_clones',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('description', sa.String(length=1024), nullable=True),
            sa.Column('reference_asset_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('extracted_lut_path', sa.String(length=1024), nullable=True),
            sa.Column('color_parameters', sa.JSON(), nullable=True),
            sa.Column('is_public', sa.Boolean(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['reference_asset_id'], ['media_assets.id'], ondelete='SET NULL'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_style_clones_is_public', 'style_clones', ['is_public'], unique=False)
        op.create_index('ix_style_clones_reference_asset', 'style_clones', ['reference_asset_id'], unique=False)
    if 'video_templates' not in existing:
        op.create_table('video_templates',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('name', sa.String(length=255), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('audio_asset_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('beatmap', sa.JSON(), nullable=True),
            sa.Column('media_slots', sa.JSON(), nullable=True),
            sa.Column('global_effects', sa.JSON(), nullable=True),
            sa.Column('is_public', sa.Boolean(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['audio_asset_id'], ['media_assets.id'], ondelete='SET NULL'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_video_templates_audio_asset', 'video_templates', ['audio_asset_id'], unique=False)
        op.create_index('ix_video_templates_is_public', 'video_templates', ['is_public'], unique=False)
    if 'clip_compositing' not in existing:
        op.create_table('clip_compositing',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timeline_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('track_item_id', sa.String(length=255), nullable=False),
            sa.Column('position_x', sa.Float(), nullable=False),
            sa.Column('position_y', sa.Float(), nullable=False),
            sa.Column('scale_x', sa.Float(), nullable=False),
            sa.Column('scale_y', sa.Float(), nullable=False),
            sa.Column('rotation', sa.Float(), nullable=False),
            sa.Column('opacity', sa.Float(), nullable=False),
            sa.Column('blend_mode', sa.Enum('NORMAL', 'MULTIPLY', 'SCREEN', 'OVERLAY', 'DARKEN', 'LIGHTEN', 'SOFT_LIGHT', 'HARD_LIGHT', name='blendmode'), nullable=False),
            sa.Column('chroma_key_color', sa.String(length=7), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['timeline_id'], ['timelines.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_clip_compositing_timeline_id', 'clip_compositing', ['timeline_id'], unique=False)
    if 'collaborator_cursors' not in existing:
        op.create_table('collaborator_cursors',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timeline_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('position', sa.String(), nullable=False),
            sa.Column('last_updated', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('timeline_id', 'user_id'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['timeline_id'], ['timelines.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_collaborator_cursors_user_id', 'collaborator_cursors', ['user_id'], unique=False)
        op.create_index('ix_collaborator_cursors_timeline_id', 'collaborator_cursors', ['timeline_id'], unique=False)
    if 'dialogue_lines' not in existing:
        op.create_table('dialogue_lines',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('scene_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('character_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('text', sa.Text(), nullable=False),
            sa.Column('parenthetical', sa.String(length=255), nullable=True),
            sa.Column('order_index', sa.Integer(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['character_id'], ['characters.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['scene_id'], ['scenes.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_dialogue_lines_character_id', 'dialogue_lines', ['character_id'], unique=False)
        op.create_index('ix_dialogue_lines_scene_id', 'dialogue_lines', ['scene_id'], unique=False)
    if 'edit_operations' not in existing:
        op.create_table('edit_operations',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timeline_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('target_item_id', sa.String(length=255), nullable=True),
            sa.Column('operation_type', sa.Enum('TRIM', 'SPLIT', 'DELETE', 'MOVE', 'ADD', name='editoperationtype'), nullable=False),
            sa.Column('parameters', sa.JSON(), nullable=False),
            sa.Column('sequence_order', sa.Integer(), nullable=False),
            sa.Column('is_undone', sa.Boolean(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['timeline_id'], ['timelines.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_edit_operations_sequence', 'edit_operations', ['timeline_id', 'sequence_order'], unique=False)
        op.create_index('ix_edit_operations_project', 'edit_operations', ['project_id'], unique=False)
        op.create_index('ix_edit_operations_timeline_id', 'edit_operations', ['timeline_id'], unique=False)
        op.create_index('ix_edit_operations_timeline', 'edit_operations', ['timeline_id'], unique=False)
        op.create_index('ix_edit_operations_project_id', 'edit_operations', ['project_id'], unique=False)
    if 'effects' not in existing:
        op.create_table('effects',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timeline_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('track_item_id', sa.String(length=255), nullable=False),
            sa.Column('effect_type', sa.Enum('BLUR', 'SHARPEN', 'GLOW', 'SPEED_RAMP', 'STABILIZE', 'VIGNETTE', 'FILM_GRAIN', name='effect_type'), nullable=False),
            sa.Column('parameters', sa.JSON(), nullable=False),
            sa.Column('keyframes', sa.JSON(), nullable=True),
            sa.Column('cpu_gpu_capable', sa.Boolean(), nullable=False),
            sa.Column('order', sa.Integer(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['timeline_id'], ['timelines.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_effects_type', 'effects', ['effect_type'], unique=False)
        op.create_index('ix_effects_timeline_id', 'effects', ['timeline_id'], unique=False)
        op.create_index('ix_effects_timeline_track', 'effects', ['timeline_id', 'track_item_id'], unique=False)
    if 'graphics_layers' not in existing:
        op.create_table('graphics_layers',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timeline_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('layer_type', sa.Enum('TEXT', 'SHAPE', 'SUBTITLE', 'LOWER_THIRD', name='graphics_layer_type'), nullable=False),
            sa.Column('start_time', sa.Float(), nullable=False),
            sa.Column('duration', sa.Float(), nullable=False),
            sa.Column('content', sa.Text(), nullable=True),
            sa.Column('font_family', sa.String(length=128), nullable=False),
            sa.Column('font_size', sa.Integer(), nullable=False),
            sa.Column('font_color', sa.String(length=7), nullable=False),
            sa.Column('background_color', sa.String(length=9), nullable=True),
            sa.Column('position_x', sa.Float(), nullable=False),
            sa.Column('position_y', sa.Float(), nullable=False),
            sa.Column('opacity', sa.Float(), nullable=False),
            sa.Column('keyframes', sa.JSON(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['timeline_id'], ['timelines.id']),
        )
        op.create_index('ix_graphics_layers_timeline_id', 'graphics_layers', ['timeline_id'], unique=False)
    if 'image_on_timeline' not in existing:
        op.create_table('image_on_timeline',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timeline_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('media_asset_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('track_item_id', sa.String(length=255), nullable=False),
            sa.Column('start_time', sa.Float(), nullable=False),
            sa.Column('duration', sa.Float(), nullable=False),
            sa.Column('start_crop', sa.JSON(), nullable=True),
            sa.Column('end_crop', sa.JSON(), nullable=True),
            sa.Column('pan_x', sa.Float(), nullable=False),
            sa.Column('pan_y', sa.Float(), nullable=False),
            sa.Column('zoom_start', sa.Float(), nullable=False),
            sa.Column('zoom_end', sa.Float(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(['timeline_id'], ['timelines.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['media_asset_id'], ['media_assets.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_image_on_timeline_media_asset_id', 'image_on_timeline', ['media_asset_id'], unique=False)
        op.create_index('ix_image_on_timeline_timeline_id', 'image_on_timeline', ['timeline_id'], unique=False)
        op.create_index('ix_image_on_timeline_timeline_track', 'image_on_timeline', ['timeline_id', 'track_item_id'], unique=False)
    if 'project_locks' not in existing:
        op.create_table('project_locks',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timeline_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('locked_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(['timeline_id'], ['timelines.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_project_locks_user_id', 'project_locks', ['user_id'], unique=False)
        op.create_index('ix_project_locks_timeline_id', 'project_locks', ['timeline_id'], unique=True)
    if 'render_cache' not in existing:
        op.create_table('render_cache',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('timeline_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('cache_key', sa.String(length=255), nullable=False),
            sa.Column('storage_key', sa.String(length=500), nullable=False),
            sa.Column('size_bytes', sa.Integer(), nullable=False),
            sa.Column('is_valid', sa.Boolean(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.ForeignKeyConstraint(['timeline_id'], ['timelines.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_render_cache_timeline', 'render_cache', ['timeline_id'], unique=False)
        op.create_index('ix_render_cache_timeline_id', 'render_cache', ['timeline_id'], unique=False)
        op.create_index('ix_render_cache_project', 'render_cache', ['project_id'], unique=False)
        op.create_index('ix_render_cache_project_id', 'render_cache', ['project_id'], unique=False)
    if 'takes' not in existing:
        op.create_table('takes',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('scene_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('media_asset_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('take_number', sa.Integer(), nullable=False),
            sa.Column('rating', sa.Integer(), nullable=True),
            sa.Column('is_circle_take', sa.Boolean(), nullable=False),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['media_asset_id'], ['media_assets.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['scene_id'], ['scenes.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_takes_scene_id', 'takes', ['scene_id'], unique=False)
        op.create_index('ix_takes_media_asset_id', 'takes', ['media_asset_id'], unique=False)
    if 'color_adjustments' not in existing:
        op.create_table('color_adjustments',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('video_shot_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('story_shot_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('contrast', sa.Float(), nullable=False),
            sa.Column('brightness', sa.Float(), nullable=False),
            sa.Column('saturation', sa.Float(), nullable=False),
            sa.Column('temperature', sa.Float(), nullable=False),
            sa.Column('tint', sa.Float(), nullable=False),
            sa.Column('lut_path', sa.String(length=500), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.CheckConstraint('(video_shot_id IS NOT NULL AND story_shot_id IS NULL) OR (video_shot_id IS NULL AND story_shot_id IS NOT NULL)'),
            sa.ForeignKeyConstraint(['story_shot_id'], ['story_shots.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['video_shot_id'], ['video_shots.id'], ondelete='CASCADE'),
        )
        op.create_index('ix_color_adjustments_video_shot_id', 'color_adjustments', ['video_shot_id'], unique=False)
        op.create_index('ix_color_adjustments_story_shot_id', 'color_adjustments', ['story_shot_id'], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(_TABLES) if context.is_offline_mode() else set(inspect(bind).get_table_names())
    _drop_all(existing)
    sa.Enum(name='modelstatus').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='errorseverity').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='syncmethod').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='review_status').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='pipelinestatus').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='proxystatus').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='blendmode').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='editoperationtype').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='effect_type').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]
    sa.Enum(name='graphics_layer_type').drop(op.get_bind(), checkfirst=True)  # type: ignore[arg-type]


def _drop_all(existing) -> None:
    if 'color_adjustments' in existing:
        op.drop_index('ix_color_adjustments_video_shot_id', table_name='color_adjustments')
        op.drop_index('ix_color_adjustments_story_shot_id', table_name='color_adjustments')
        op.drop_table('color_adjustments')
    if 'takes' in existing:
        op.drop_index('ix_takes_scene_id', table_name='takes')
        op.drop_index('ix_takes_media_asset_id', table_name='takes')
        op.drop_table('takes')
    if 'render_cache' in existing:
        op.drop_index('ix_render_cache_timeline', table_name='render_cache')
        op.drop_index('ix_render_cache_timeline_id', table_name='render_cache')
        op.drop_index('ix_render_cache_project', table_name='render_cache')
        op.drop_index('ix_render_cache_project_id', table_name='render_cache')
        op.drop_table('render_cache')
    if 'project_locks' in existing:
        op.drop_index('ix_project_locks_user_id', table_name='project_locks')
        op.drop_index('ix_project_locks_timeline_id', table_name='project_locks')
        op.drop_table('project_locks')
    if 'image_on_timeline' in existing:
        op.drop_index('ix_image_on_timeline_media_asset_id', table_name='image_on_timeline')
        op.drop_index('ix_image_on_timeline_timeline_id', table_name='image_on_timeline')
        op.drop_index('ix_image_on_timeline_timeline_track', table_name='image_on_timeline')
        op.drop_table('image_on_timeline')
    if 'graphics_layers' in existing:
        op.drop_index('ix_graphics_layers_timeline_id', table_name='graphics_layers')
        op.drop_table('graphics_layers')
    if 'effects' in existing:
        op.drop_index('ix_effects_type', table_name='effects')
        op.drop_index('ix_effects_timeline_id', table_name='effects')
        op.drop_index('ix_effects_timeline_track', table_name='effects')
        op.drop_table('effects')
    if 'edit_operations' in existing:
        op.drop_index('ix_edit_operations_sequence', table_name='edit_operations')
        op.drop_index('ix_edit_operations_project', table_name='edit_operations')
        op.drop_index('ix_edit_operations_timeline_id', table_name='edit_operations')
        op.drop_index('ix_edit_operations_timeline', table_name='edit_operations')
        op.drop_index('ix_edit_operations_project_id', table_name='edit_operations')
        op.drop_table('edit_operations')
    if 'dialogue_lines' in existing:
        op.drop_index('ix_dialogue_lines_character_id', table_name='dialogue_lines')
        op.drop_index('ix_dialogue_lines_scene_id', table_name='dialogue_lines')
        op.drop_table('dialogue_lines')
    if 'collaborator_cursors' in existing:
        op.drop_index('ix_collaborator_cursors_user_id', table_name='collaborator_cursors')
        op.drop_index('ix_collaborator_cursors_timeline_id', table_name='collaborator_cursors')
        op.drop_table('collaborator_cursors')
    if 'clip_compositing' in existing:
        op.drop_index('ix_clip_compositing_timeline_id', table_name='clip_compositing')
        op.drop_table('clip_compositing')
    if 'video_templates' in existing:
        op.drop_index('ix_video_templates_audio_asset', table_name='video_templates')
        op.drop_index('ix_video_templates_is_public', table_name='video_templates')
        op.drop_table('video_templates')
    if 'style_clones' in existing:
        op.drop_index('ix_style_clones_is_public', table_name='style_clones')
        op.drop_index('ix_style_clones_reference_asset', table_name='style_clones')
        op.drop_table('style_clones')
    if 'scenes' in existing:
        op.drop_index('ix_scenes_screenplay_id', table_name='scenes')
        op.drop_table('scenes')
    if 'proxy_media' in existing:
        op.drop_index('ix_proxy_media_asset', table_name='proxy_media')
        op.drop_index('ix_proxy_media_media_asset_id', table_name='proxy_media')
        op.drop_index('ix_proxy_media_status', table_name='proxy_media')
        op.drop_table('proxy_media')
    if 'multicam_sequences' in existing and 'multicam_angles' in existing and op.get_bind().dialect.name == 'postgresql':
        op.drop_constraint('fk_multicam_sequences_active_angle_id', 'multicam_sequences', type_='foreignkey')
        op.drop_constraint('fk_multicam_sequences_audio_source_angle_id', 'multicam_sequences', type_='foreignkey')
    if 'multicam_angles' in existing:
        op.drop_index('ix_multicam_angles_sequence_id', table_name='multicam_angles')
        op.drop_index('ix_multicam_angles_media_asset_id', table_name='multicam_angles')
        op.drop_table('multicam_angles')
    if 'media_markers' in existing:
        op.drop_index('ix_media_markers_asset_id', table_name='media_markers')
        op.drop_table('media_markers')
    if 'media_bin_assets' in existing:
        op.drop_table('media_bin_assets')
    if 'media_asset_tags' in existing:
        op.drop_table('media_asset_tags')
    if 'error_to_learning_pipeline' in existing:
        op.drop_index('ix_error_to_learning_pipeline_error_event_id', table_name='error_to_learning_pipeline')
        op.drop_index('ix_error_to_learning_pipeline_applied_to_model_id', table_name='error_to_learning_pipeline')
        op.drop_table('error_to_learning_pipeline')
    if 'characters' in existing:
        op.drop_index('ix_characters_screenplay_id', table_name='characters')
        op.drop_table('characters')
    if 'screenplays' in existing:
        op.drop_index('ix_screenplays_project_id', table_name='screenplays')
        op.drop_table('screenplays')
    if 'review_links' in existing:
        op.drop_index('ix_review_links_project_id', table_name='review_links')
        op.drop_table('review_links')
    if 'review_comments' in existing:
        op.drop_index('ix_review_comments_user_id', table_name='review_comments')
        op.drop_index('ix_review_comments_project_id', table_name='review_comments')
        op.drop_table('review_comments')
    if 'multicam_sequences' in existing:
        op.drop_index('ix_multicam_sequences_project_id', table_name='multicam_sequences')
        op.drop_index('ix_multicam_sequences_active_angle_id', table_name='multicam_sequences')
        op.drop_index('ix_multicam_sequences_audio_source_angle_id', table_name='multicam_sequences')
        op.drop_table('multicam_sequences')
    if 'media_bins' in existing:
        op.drop_index('ix_media_bins_project_id', table_name='media_bins')
        op.drop_index('ix_media_bins_parent_id', table_name='media_bins')
        op.drop_table('media_bins')
    if 'editor_decision_patterns' in existing:
        op.drop_index('ix_editor_decision_patterns_project_id', table_name='editor_decision_patterns')
        op.drop_index('ix_editor_decision_patterns_user_id', table_name='editor_decision_patterns')
        op.drop_table('editor_decision_patterns')
    if 'ai_error_events' in existing:
        op.drop_index('ix_ai_error_events_project_id', table_name='ai_error_events')
        op.drop_index('ix_ai_error_events_user_id', table_name='ai_error_events')
        op.drop_table('ai_error_events')
    if 'user_preferences' in existing:
        op.drop_index('ix_user_preferences_user_id', table_name='user_preferences')
        op.drop_table('user_preferences')
    if 'notifications' in existing:
        op.drop_index('ix_notifications_user_id', table_name='notifications')
        op.drop_table('notifications')
    if 'model_registry' in existing:
        op.drop_table('model_registry')
    if 'media_tags' in existing:
        op.drop_table('media_tags')
