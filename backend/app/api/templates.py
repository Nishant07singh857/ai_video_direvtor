"""Templates API endpoints for Phase 51 & 52."""


import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from fastapi import HTTPException, status
from sqlalchemy import or_, select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, get_owned_project
from app.models import MediaAsset, MediaType, Timeline, TimelineStatus, User
from app.models.template import VideoTemplate
from app.schemas.animation import AnimationRequest
from app.schemas.background import BackgroundRequest
from app.services.template_engine import get_template_engine
from app.services.template_flow_service import (
    TemplateFlowError,
    extract_template_from_video,
    generate_timeline_from_template,
    get_visible_template,
    match_template_media,
    serialize_template,
)
from app.services.video_cloner import get_video_style_cloner
from app.services.storage import get_storage_service
from app.core.timeline import normalize_timeline

router = APIRouter()
logger = logging.getLogger(__name__)


# â”€â”€ Request / Response schemas â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class MediaItem(BaseModel):
    media_asset_id: uuid.UUID
    storage_key: str
    duration: float = Field(default=0.0, ge=0.0)
    theme: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None


class ApplyTemplateRequest(BaseModel):
    template_id: str
    user_media: List[MediaItem]


class CloneStyleRequest(BaseModel):
    reference_video_path: str
    user_media: List[MediaItem]


class ProjectCloneStyleRequest(BaseModel):
    reference_media_id: uuid.UUID
    raw_media_ids: List[uuid.UUID] = Field(min_length=1, max_length=100)


class ProjectApplyTemplateRequest(BaseModel):
    template_id: uuid.UUID
    raw_media_ids: List[uuid.UUID] = Field(min_length=1, max_length=100)


class TemplateResponse(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    beatmap: Optional[List[float]] = None
    media_slots: Optional[List[Dict[str, Any]]] = None
    global_effects: Optional[Dict[str, Any]] = None
    is_public: bool
    created_at: str


# â”€â”€ Endpoints â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@router.post("/apply", status_code=status.HTTP_200_OK)
async def apply_template(
    body: ApplyTemplateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Apply a saved template to the provided user media."""
    try:
        template_id = uuid.UUID(body.template_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid template_id")

    engine = get_template_engine()
    media_dicts = [m.model_dump() for m in body.user_media]
    media_ids = [m.media_asset_id for m in body.user_media]
    owned = await db.execute(
        select(MediaAsset.id)
        .join(MediaAsset.project)
        .where(MediaAsset.id.in_(media_ids), MediaAsset.project.has(user_id=current_user.id))
    )
    owned_ids = {row[0] for row in owned.all()}
    if owned_ids != set(media_ids):
        raise HTTPException(status_code=403, detail="Media does not belong to the authenticated user")
    assets_result = await db.execute(select(MediaAsset).where(MediaAsset.id.in_(media_ids)))
    assets_by_id = {asset.id: asset for asset in assets_result.scalars().all()}
    if any(assets_by_id[media_id].storage_key != media.storage_key for media_id, media in zip(media_ids, body.user_media)):
        raise HTTPException(status_code=400, detail="Media storage keys do not match the database")

    try:
        timeline = await engine.apply_template(template_id, media_dicts)
    except ValueError as exc:
        logger.warning("Template apply failed: %s", exc)
        raise HTTPException(status_code=404, detail="Template not found") from exc

    return {"status": "ok", "timeline": timeline}


@router.post("/projects/{project_id}/clone", status_code=status.HTTP_200_OK)
async def clone_project_style(
    project_id: uuid.UUID,
    body: ProjectCloneStyleRequest,
    project=Depends(get_owned_project),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Analyse one uploaded reference and apply its style to uploaded footage."""
    media_ids = [body.reference_media_id, *body.raw_media_ids]
    result = await db.execute(
        select(MediaAsset).where(
            MediaAsset.project_id == project_id,
            MediaAsset.id.in_(media_ids),
            MediaAsset.media_type == MediaType.VIDEO,
        )
    )
    media_by_id = {asset.id: asset for asset in result.scalars().all()}
    if len(media_by_id) != len(set(media_ids)):
        raise HTTPException(status_code=400, detail="Reference and raw media must be project videos")
    if body.reference_media_id in body.raw_media_ids:
        raise HTTPException(status_code=400, detail="Reference media cannot also be raw media")

    storage = get_storage_service()
    reference = media_by_id[body.reference_media_id]
    raw_media = [media_by_id[media_id] for media_id in body.raw_media_ids]
    reference_path = storage.get_path(reference.storage_key)
    user_media = [
        {
            "media_asset_id": str(asset.id),
            "storage_key": asset.storage_key,
            "duration": float(asset.duration or 0.0),
            "width": asset.width,
            "height": asset.height,
        }
        for asset in raw_media
    ]
    try:
        result = await get_video_style_cloner().clone_style(reference_path, user_media)
    except FileNotFoundError as exc:
        logger.warning("Project style clone media missing: %s", exc)
        raise HTTPException(status_code=404, detail="Reference media not found") from exc
    except ValueError as exc:
        logger.warning("Project style clone rejected: %s", exc)
        raise HTTPException(status_code=422, detail="Could not clone project style") from exc

    timeline_json = normalize_timeline(result["timeline"])
    latest_result = await db.execute(
        select(func.max(Timeline.version_number)).where(Timeline.project_id == project_id)
    )
    version = int(latest_result.scalar() or 0) + 1
    timeline = Timeline(
        project_id=project_id,
        version_number=version,
        timeline_json=timeline_json,
        total_duration=float(timeline_json.get("total_duration", 0.0)),
        status=TimelineStatus.DRAFT,
    )
    db.add(timeline)
    await db.commit()
    await db.refresh(timeline)
    return {
        "status": "ok",
        "template_id": result.get("template_id"),
        "template": result.get("template"),
        "analysis": result.get("analysis"),
        "timeline_id": str(timeline.id),
        "timeline": timeline_json,
    }


@router.post("/clone", status_code=status.HTTP_200_OK)
async def clone_legacy_style(
    body: CloneStyleRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Compatibility endpoint restricted to media owned by the caller.

    Clients must reference an uploaded media asset, never an arbitrary server
    path. New clients should use the project-scoped endpoint above.
    """
    media_ids = [item.media_asset_id for item in body.user_media]
    result = await db.execute(
        select(MediaAsset)
        .join(MediaAsset.project)
        .where(MediaAsset.id.in_(media_ids), MediaAsset.project.has(user_id=current_user.id))
    )
    assets = {asset.id: asset for asset in result.scalars().all()}
    if len(assets) != len(set(media_ids)):
        raise HTTPException(status_code=403, detail="Media does not belong to the authenticated user")
    storage = get_storage_service()
    allowed_reference_paths = {
        str(Path(storage.get_path(asset.storage_key)).resolve()) for asset in assets.values()
    }
    try:
        requested_reference = str(Path(body.reference_video_path).resolve())
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid reference media path") from exc
    if requested_reference not in allowed_reference_paths:
        raise HTTPException(status_code=400, detail="Reference must be one of the caller's uploaded media assets")
    media_dicts = []
    for item in body.user_media:
        asset = assets[item.media_asset_id]
        if asset.storage_key != item.storage_key:
            raise HTTPException(status_code=400, detail="Media storage keys do not match the database")
        media_dicts.append(
            {
                **item.model_dump(),
                "storage_key": asset.storage_key,
                "duration": float(asset.duration or item.duration or 0.0),
            }
        )
    try:
        result = await get_video_style_cloner().clone_style(requested_reference, media_dicts)
    except FileNotFoundError as exc:
        logger.warning("Style clone media missing: %s", exc)
        raise HTTPException(status_code=404, detail="Reference media not found") from exc
    return {"status": "ok", **result}


@router.post("/projects/{project_id}/apply", status_code=status.HTTP_200_OK)
async def apply_project_template(
    project_id: uuid.UUID,
    body: ProjectApplyTemplateRequest,
    project=Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Apply a saved public template to raw videos in the current project."""

    template_result = await db.execute(
        select(VideoTemplate).where(
            VideoTemplate.id == body.template_id,
            VideoTemplate.is_public.is_(True),
        )
    )
    template = template_result.scalar_one_or_none()
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")

    media_result = await db.execute(
        select(MediaAsset).where(
            MediaAsset.project_id == project_id,
            MediaAsset.id.in_(body.raw_media_ids),
            MediaAsset.media_type == MediaType.VIDEO,
        )
    )
    assets = {asset.id: asset for asset in media_result.scalars().all()}
    if len(assets) != len(set(body.raw_media_ids)):
        raise HTTPException(status_code=400, detail="All raw media must be videos in this project")

    user_media = [
        {
            "media_asset_id": str(asset.id),
            "storage_key": asset.storage_key,
            "duration": float(asset.duration or 0.0),
            "width": asset.width,
            "height": asset.height,
        }
        for asset in (assets[media_id] for media_id in body.raw_media_ids)
    ]
    try:
        timeline_json = normalize_timeline(
            await get_template_engine().apply_template(body.template_id, user_media)
        )
    except ValueError as exc:
        logger.warning("Project template apply rejected: %s", exc)
        raise HTTPException(status_code=422, detail="Could not apply template") from exc

    metadata = dict(timeline_json.get("metadata") or {})
    metadata["director"] = {
        "mode": "saved_template",
        "template_id": str(template.id),
        "template_name": template.name,
    }
    timeline_json["metadata"] = metadata
    latest_result = await db.execute(
        select(func.max(Timeline.version_number)).where(Timeline.project_id == project_id)
    )
    timeline = Timeline(
        project_id=project_id,
        version_number=int(latest_result.scalar() or 0) + 1,
        timeline_json=timeline_json,
        total_duration=float(timeline_json.get("total_duration", 0.0)),
        status=TimelineStatus.DRAFT,
    )
    db.add(timeline)
    await db.commit()
    await db.refresh(timeline)
    return {
        "status": "ok",
        "template_id": str(template.id),
        "timeline_id": str(timeline.id),
        "timeline": timeline_json,
    }


@router.get("", status_code=status.HTTP_200_OK)
async def list_public_templates(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """List public templates plus the caller's own templates (paginated;
    each row carries full media_slots/global_effects JSON)."""
    where = or_(
        VideoTemplate.is_public.is_(True),
        VideoTemplate.created_by == current_user.id,
    )
    total = (await db.execute(
        select(func.count()).select_from(VideoTemplate).where(where)
    )).scalar_one()
    result = await db.execute(
        select(VideoTemplate).where(where)
        .order_by(VideoTemplate.created_at.desc())
        .limit(limit).offset(offset)
    )
    templates = result.scalars().all()

    items = [
        TemplateResponse(
            id=str(t.id),
            name=t.name,
            description=t.description,
            beatmap=t.beatmap,
            media_slots=t.media_slots,
            global_effects=t.global_effects,
            is_public=t.is_public,
            created_at=t.created_at.isoformat(),
        ).model_dump()
        for t in templates
    ]

    return {"templates": items, "total": total, "limit": limit, "offset": offset}


# ── Template-upload flow ────────────────────────────────────────────────────
# Extract a template from a reference video, match project media into its
# slots, generate a timeline.  Logic lives in template_flow_service; these
# handlers only validate shapes and map TemplateFlowError to HTTP.

class FromVideoRequest(BaseModel):
    project_id: uuid.UUID
    media_asset_id: uuid.UUID
    name: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    is_public: bool = False
    run_analysis: bool = True


class MatchTemplateRequest(BaseModel):
    project_id: uuid.UUID
    media_asset_ids: List[uuid.UUID] = Field(min_length=1, max_length=100)
    texts: Optional[Dict[str, str]] = None


class SlotAssignment(BaseModel):
    slot_index: int
    media_asset_id: uuid.UUID


class GenerateTemplateRequest(BaseModel):
    project_id: uuid.UUID
    assignments: Optional[List[SlotAssignment]] = None
    media_asset_ids: Optional[List[uuid.UUID]] = Field(default=None, max_length=100)
    texts: Optional[Dict[str, str]] = None
    use_placeholder_text: bool = False
    # User-uploaded audio (project asset) + optional beat-synced cuts.
    # The app never fetches trending/copyrighted songs.
    audio_asset_id: Optional[uuid.UUID] = None
    beat_sync: bool = False
    # Background har template par (catalog apply jaisa hi contract).
    background: Optional[BackgroundRequest] = None
    background_scope: str = Field(default="all", pattern="^(all|slot)$")
    background_slot: Optional[int] = Field(default=None, ge=0, le=200)
    background_asset_id: Optional[uuid.UUID] = None
    # Animation default ON mazedaar; enabled=false par static.
    animation: Optional[AnimationRequest] = None


def _flow_http(exc: TemplateFlowError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("/from-video", status_code=status.HTTP_201_CREATED)
async def create_template_from_video(
    body: FromVideoRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Extract a template (slots/beatmap/text placeholders) from a video.

    Uses existing shot analysis + perception rows; triggers shot detection
    when no shots exist yet (unless run_analysis=false).  The beatmap is
    shot-boundary timing, not music beats — see warnings in the response.
    """
    try:
        return await extract_template_from_video(
            db, current_user,
            project_id=body.project_id,
            media_asset_id=body.media_asset_id,
            name=body.name,
            description=body.description,
            is_public=body.is_public,
            run_analysis=body.run_analysis,
        )
    except TemplateFlowError as exc:
        raise _flow_http(exc)


# ── Built-in template catalog (100-200 ready templates) ────────────────────
# Recipe-generated library; preview cards are style cards, not rendered
# previews.  Apply seeds the template into the DB (idempotent) and runs
# the template flow with the user's own assets; with an instruction it
# goes through the auto pro-editor instead.

class CatalogApplyRequest(BaseModel):
    project_id: uuid.UUID
    media_asset_ids: List[uuid.UUID] = Field(min_length=1, max_length=100)
    texts: Optional[Dict[str, str]] = None
    instruction: Optional[str] = Field(default=None, max_length=2000)
    allow_reuse: bool = True
    audio_asset_id: Optional[uuid.UUID] = None
    # None = template default (ig-beat-sync on, others off).
    beat_sync: Optional[bool] = None
    # Same render contract as POST /projects/{id}/auto-editor: applying a
    # template must produce a render job (preview/download), not only a
    # timeline. "none" keeps the old timeline-only behaviour explicitly.
    render: str = Field(default="export", pattern="^(preview|export|none)$")
    duration_seconds: Optional[float] = Field(default=None, gt=0, le=3600)
    aspect_ratio: Optional[str] = None
    # Background har template par (rang/gradient/apni photo-video/
    # blur/transparent + adjust); scope=all poori video, slot=ek slot.
    background: Optional[BackgroundRequest] = None
    background_scope: str = Field(default="all", pattern="^(all|slot)$")
    background_slot: Optional[int] = Field(default=None, ge=0, le=200)
    background_asset_id: Optional[uuid.UUID] = None
    # Animation default ON mazedaar; enabled=false par static.
    animation: Optional[AnimationRequest] = None


@router.get("/catalog", status_code=status.HTTP_200_OK)
async def list_catalog(
    q: str = "", category: str = "", group: str = "", section: str = "",
    aspect_ratio: str = "", limit: int = Query(60, ge=1, le=200), offset: int = Query(0, ge=0, le=100000),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    from app.services.template_catalog_service import search_catalog
    return search_catalog(q=q, category=category, group=group, section=section,
                          aspect_ratio=aspect_ratio,
                          limit=max(1, min(limit, 200)), offset=max(0, offset))


@router.get("/catalog/{slug}", status_code=status.HTTP_200_OK)
async def get_catalog_item(
    slug: str,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    from app.services.template_catalog_service import get_catalog_template
    tpl = get_catalog_template(slug)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template catalog me nahi hai")
    return {"template": tpl}


@router.post("/catalog/{slug}/apply", status_code=status.HTTP_201_CREATED)
async def apply_catalog_template(
    slug: str,
    body: CatalogApplyRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    from app.services.template_catalog_service import (
        get_catalog_template, seed_catalog_template,
    )
    tpl = get_catalog_template(slug)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template catalog me nahi hai")
    if body.instruction:
        from app.services.auto_editor_service import (
            AutoEditorError, build_auto_edit,
        )
        try:
            result = await build_auto_edit(
                db, current_user, project_id=body.project_id,
                instruction=body.instruction,
                media_asset_ids=body.media_asset_ids, template_slug=slug,
                duration_seconds=body.duration_seconds,
                aspect_ratio=body.aspect_ratio,
                background=(body.background.to_cfg()
                            if body.background else None),
                background_scope=body.background_scope,
                background_slot=body.background_slot,
                background_asset_id=body.background_asset_id,
                animation=(body.animation.to_cfg()
                           if body.animation else None))
        except AutoEditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        from app.api.auto_editor import queue_render_for_result
        result = await queue_render_for_result(
            db, current_user, body.project_id, result, body.render)
        return {"template_slug": slug, **result}
    row = await seed_catalog_template(db, slug)
    assignments = None
    if body.allow_reuse and len(body.media_asset_ids) < tpl["slot_count"]:
        assignments = [
            {"slot_index": i,
             "media_asset_id": body.media_asset_ids[i % len(body.media_asset_ids)]}
            for i in range(tpl["slot_count"])
        ]
    try:
        result = await generate_timeline_from_template(
            db, current_user, template_id=row.id, project_id=body.project_id,
            assignments=assignments,
            media_asset_ids=None if assignments else body.media_asset_ids,
            texts=body.texts, use_placeholder_text=True,
            audio_asset_id=body.audio_asset_id,
            beat_sync=(bool(tpl.get("beat_sync"))
                       if body.beat_sync is None else body.beat_sync),
            background=(body.background.to_cfg()
                        if body.background else None),
            background_scope=body.background_scope,
            background_slot=body.background_slot,
            background_asset_id=body.background_asset_id,
            animation=(body.animation.to_cfg()
                       if body.animation else None))
    except TemplateFlowError as exc:
        raise _flow_http(exc)
    # Normalize to the auto-editor result shape the UI renders
    # (duration/aspect/explanations) and queue the render, so
    # "Video Banao" with a template returns preview/download too.
    timeline_json = result.get("timeline") or {}
    result.setdefault("duration_seconds",
                      timeline_json.get("total_duration") or tpl.get("duration_seconds"))
    result.setdefault("aspect_ratio", tpl.get("aspect_ratio"))
    result.setdefault("explanations",
                      [f"Template '{tpl.get('name', slug)}' lagaya gaya — "
                       f"{len(result.get('assignments') or [])} slot(s) me media rakha."])
    result.setdefault("missing_requests", [])
    from app.api.auto_editor import queue_render_for_result
    result = await queue_render_for_result(
        db, current_user, body.project_id, result, body.render)
    return {"template_slug": slug, "catalog_template_id": str(row.id), **result}


@router.get("/{template_id}", status_code=status.HTTP_200_OK)
async def get_template(
    template_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Get one template the caller owns or that is public (else 404)."""
    try:
        template = await get_visible_template(db, template_id, current_user)
    except TemplateFlowError as exc:
        raise _flow_http(exc)
    return {"template": serialize_template(template)}


@router.post("/{template_id}/match", status_code=status.HTTP_200_OK)
async def match_template(
    template_id: uuid.UUID,
    body: MatchTemplateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Score project media (video/photos) against slots, greedy assignment.

    No asset is reused; unfilled slots are listed when media is insufficient.
    """
    try:
        return await match_template_media(
            db, current_user,
            template_id=template_id,
            project_id=body.project_id,
            media_asset_ids=body.media_asset_ids,
            texts=body.texts,
        )
    except TemplateFlowError as exc:
        raise _flow_http(exc)


@router.post("/{template_id}/generate", status_code=status.HTTP_201_CREATED)
async def generate_from_template(
    template_id: uuid.UUID,
    body: GenerateTemplateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Generate + persist a timeline from assignments (or auto-match)."""
    try:
        return await generate_timeline_from_template(
            db, current_user,
            template_id=template_id,
            project_id=body.project_id,
            assignments=(
                [a.model_dump() for a in body.assignments]
                if body.assignments else None
            ),
            media_asset_ids=body.media_asset_ids,
            texts=body.texts,
            use_placeholder_text=body.use_placeholder_text,
            audio_asset_id=body.audio_asset_id,
            beat_sync=body.beat_sync,
            background=(body.background.to_cfg()
                        if body.background else None),
            background_scope=body.background_scope,
            background_slot=body.background_slot,
            background_asset_id=body.background_asset_id,
            animation=(body.animation.to_cfg()
                       if body.animation else None),
        )
    except TemplateFlowError as exc:
        raise _flow_http(exc)
