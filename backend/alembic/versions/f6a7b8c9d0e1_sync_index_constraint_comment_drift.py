"""Sync index/unique-constraint/comment drift found by alembic check on Postgres.

First real-Postgres CI run (2026-12-17) showed ORM metadata declares
indexes, named unique constraints, and column comments that the frozen
historical migrations never created. This migration brings a migrated
database exactly in line with the models; no table/column changes.

Revision ID: f6a7b8c9d0e1
Revises: d3f4a5b6c7e8
"""
from alembic import context, op
import sqlalchemy as sa

revision = "f6a7b8c9d0e1"
down_revision = "d3f4a5b6c7e8"
branch_labels = None
depends_on = None

# (index_name, table, [columns])
ADD_INDEXES = [
    ("ix_analysis_jobs_media_asset_id", "analysis_jobs", ["media_asset_id"]),
    ("ix_audio_analysis_media_asset_id", "audio_analysis", ["media_asset_id"]),
    ("ix_keyframes_media_asset_id", "keyframes", ["media_asset_id"]),
    ("ix_keyframes_shot_id", "keyframes", ["shot_id"]),
    ("ix_knowledge_edges_project_id", "knowledge_edges", ["project_id"]),
    ("ix_knowledge_edges_source_node_id", "knowledge_edges", ["source_node_id"]),
    ("ix_knowledge_edges_target_node_id", "knowledge_edges", ["target_node_id"]),
    ("ix_knowledge_nodes_project_id", "knowledge_nodes", ["project_id"]),
    ("ix_media_assets_project_id", "media_assets", ["project_id"]),
    ("ix_projects_user_id", "projects", ["user_id"]),
    ("ix_render_jobs_preset_id", "render_jobs", ["preset_id"]),
    ("ix_render_jobs_project_id", "render_jobs", ["project_id"]),
    ("ix_render_jobs_timeline_id", "render_jobs", ["timeline_id"]),
    ("ix_shot_rankings_project_id", "shot_rankings", ["project_id"]),
    ("ix_shot_rankings_story_candidate_id", "shot_rankings", ["story_candidate_id"]),
    ("ix_shot_rankings_video_shot_id", "shot_rankings", ["video_shot_id"]),
    ("ix_story_candidates_project_id", "story_candidates", ["project_id"]),
    ("ix_story_shots_story_candidate_id", "story_shots", ["story_candidate_id"]),
    ("ix_story_shots_video_shot_id", "story_shots", ["video_shot_id"]),
    ("ix_timelines_project_id", "timelines", ["project_id"]),
    ("ix_timelines_story_candidate_id", "timelines", ["story_candidate_id"]),
    ("ix_transcript_segments_media_asset_id", "transcript_segments", ["media_asset_id"]),
    ("ix_video_scenes_media_asset_id", "video_scenes", ["media_asset_id"]),
    ("ix_video_shots_media_asset_id", "video_shots", ["media_asset_id"]),
]

# (table, old_constraint_name, new_constraint_name)
RENAME_UNIQUES = [
    ("collaborator_cursors", "collaborator_cursors_timeline_id_user_id_key", "uix_timeline_user_cursor"),
    ("organization_members", "organization_members_organization_id_user_id_key", "uix_org_user_member"),
    ("project_collaborators", "project_collaborators_project_id_user_id_key", "uix_project_user_collab"),
]

# (table, column, comment, existing_type)
COMMENTS = [
    ("image_on_timeline", "start_crop", '{"x":0,"y":0,"w":1,"h":1}', sa.JSON()),
    ("image_on_timeline", "end_crop", '{"x":0.1,"y":0.1,"w":0.8,"h":0.8}', sa.JSON()),
    ("style_clones", "extracted_lut_path", "Path to generated LUT file", sa.String(length=1024)),
    ("style_clones", "color_parameters", "Extracted color values (brightness, contrast, etc.)", sa.JSON()),
    ("video_templates", "beatmap", "Array of float timestamps for beat sync", sa.JSON()),
    ("video_templates", "media_slots", "Array of {slot_index, duration, target_theme, aspect_ratio}", sa.JSON()),
    ("video_templates", "global_effects", "{color_lut, transitions}", sa.JSON()),
]


def _existing():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return inspector


def upgrade() -> None:
    if context.is_offline_mode():
        # Offline SQL generation (tests): no inspector available; emit the
        # index DDL unconditionally and skip constraint/comment ALTERs.
        for name, table, cols in ADD_INDEXES:
            op.create_index(name, table, cols, unique=False)
        return
    inspector = _existing()
    for name, table, cols in ADD_INDEXES:
        existing = {ix["name"] for ix in inspector.get_indexes(table)}
        if name not in existing:
            op.create_index(name, table, cols, unique=False)

    if op.get_bind().dialect.name != "postgresql":
        # SQLite cannot ALTER constraints or set column comments; the drift
        # this migration fixes is Postgres-only (indexes above still apply).
        return

    for table, old, new in RENAME_UNIQUES:
        names = {uc["name"] for uc in inspector.get_unique_constraints(table)}
        if old in names and new not in names:
            op.execute(
                f'ALTER TABLE "{table}" RENAME CONSTRAINT "{old}" TO "{new}"'
            )

    # ORM declares storage_key unique=True (a unique constraint); historical
    # migrations created a unique index instead. Convert index -> constraint.
    for table, index_name in (
        ("keyframes", "ix_keyframes_storage_key"),
        ("media_assets", "ix_media_assets_storage_key"),
    ):
        existing = {ix["name"] for ix in inspector.get_indexes(table)}
        if index_name in existing:
            op.drop_index(index_name, table_name=table)
        uc_names = {uc["name"] for uc in inspector.get_unique_constraints(table)}
        constraint_name = f"{table}_storage_key_key"
        if constraint_name not in uc_names:
            op.create_unique_constraint(constraint_name, table, ["storage_key"])

    # ORM has no checksum index.
    existing = {ix["name"] for ix in inspector.get_indexes("media_assets")}
    if "ix_media_assets_checksum" in existing:
        op.drop_index("ix_media_assets_checksum", table_name="media_assets")

    for table, column, comment, col_type in COMMENTS:
        op.alter_column(
            table, column,
            existing_type=col_type,
            existing_nullable=True,
            comment=comment,
        )


def downgrade() -> None:
    if context.is_offline_mode():
        for name, table, _cols in reversed(ADD_INDEXES):
            op.drop_index(name, table_name=table)
        return
    if op.get_bind().dialect.name != "postgresql":
        for name, table, _cols in reversed(ADD_INDEXES):
            op.drop_index(name, table_name=table)
        return
    for table, column, _comment, col_type in COMMENTS:
        op.alter_column(
            table, column,
            existing_type=col_type,
            existing_nullable=True,
            comment=None,
        )
    op.create_index("ix_media_assets_checksum", "media_assets", ["checksum"], unique=False)
    for table, index_name in (
        ("keyframes", "ix_keyframes_storage_key"),
        ("media_assets", "ix_media_assets_storage_key"),
    ):
        op.drop_constraint(f"{table}_storage_key_key", table, type_="unique")
        op.create_index(index_name, table, ["storage_key"], unique=True)
    for table, old, new in RENAME_UNIQUES:
        op.execute(f'ALTER TABLE "{table}" RENAME CONSTRAINT "{new}" TO "{old}"')
    for name, table, _cols in reversed(ADD_INDEXES):
        op.drop_index(name, table_name=table)
