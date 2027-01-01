"""Auto pro-editor API: bolkar edit for non-editors.

POST /projects/{id}/auto-editor  {instruction, media_asset_ids?,
duration_seconds?, aspect_ratio?, template_slug?, render?}
  -> timeline version + decisions ("kya-kya kiya") + missing requests,
     optionally dispatching preview/export render immediately.
GET  /auto-editor/capabilities   -> honest capability/mode labels.
POST /projects/{id}/auto-editor/blender -> real 3D scene render route;
     honest 501 when Blender is not installed on this machine.
"""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.idempotency import (
    claim_or_replay,
    complete_claim,
    normalize_key,
    release_claim,
    request_fingerprint,
)
from app.models import User
from app.services.auto_editor_service import (
    PARSER_SCOPE, AutoEditorError, blender_status, build_auto_edit,
    resolve_blender,
)
from app.schemas.animation import AnimationRequest
from app.schemas.background import BackgroundRequest
from app.services.editing_rulebook import rulebook_summary
from app.services.background_service import GRADIENT_PRESETS
from app.services.template_catalog_service import catalog_count

router = APIRouter()


class AutoEditorRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)
    media_asset_ids: Optional[List[uuid.UUID]] = Field(default=None, max_length=100)
    duration_seconds: Optional[float] = Field(default=None, gt=0, le=3600)
    aspect_ratio: Optional[str] = None
    template_slug: Optional[str] = None
    render: str = Field(default="preview", pattern="^(preview|export|none)$")
    # Background har template par: rang/gradient/apni photo-video/
    # blur/transparent + adjust.  scope=all poori video, slot=ek slot.
    background: Optional[BackgroundRequest] = None
    background_scope: str = Field(default="all", pattern="^(all|slot)$")
    background_slot: Optional[int] = Field(default=None, ge=0, le=200)
    background_asset_id: Optional[uuid.UUID] = None
    # Animation default ON mazedaar; enabled=false par static.
    animation: Optional[AnimationRequest] = None


@router.get("/auto-editor/capabilities")
async def auto_editor_capabilities(
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    llm = bool(settings.LLM_ENABLED and settings.LLM_API_URL and settings.LLM_MODEL)
    hf = bool(settings.HF_MODEL_ID and settings.HF_API_TOKEN)
    from app.services.music_bed_service import list_music_beds
    from app.services.perception_service import perception_status

    return {
        "instruction_mode": ("llm_planner" if llm else
                             "hf_model_planner" if hf else
                             "deterministic_parser"),
        "parser_scope": None if (llm or hf) else PARSER_SCOPE,
        "llm": settings.llm_config_status(),
        "hf_model": settings.hf_config_status(),
        "perception_enabled": bool(settings.PERCEPTION_ENABLED),
        "perception": perception_status(),
        "transcription_enabled": bool(settings.TRANSCRIPTION_ENABLED),
        "music_beds": list_music_beds(),
        "music_bed_enabled": bool(settings.MUSIC_BED_ENABLED),
        "template_catalog_count": catalog_count(),
        "background": {
            "types": ["none", "solid", "gradient", "media", "blur",
                      "transparent"],
            "gradient_presets": sorted(GRADIENT_PRESETS),
            "adjust": ["fit", "scale", "position_x", "position_y",
                       "blur", "brightness", "opacity", "overlay",
                       "fg_scale", "fg_position_x", "fg_position_y"],
            "scope": ["all", "slot"],
            "note": ("Har template par background badal sakte ho: "
                     "rang, gradient, apni photo/video, blurred, "
                     "transparent; bolkar bhi -- \"background neela "
                     "karo\"."),
        },
        "animation": {
            "default": "mazedaar (ON)",
            "styles": ["mazedaar", "professional", "shaant"],
            "entrance": ["pop", "bounce", "slide_up", "slide_left",
                         "slide_right", "flip", "fade_zoom"],
            "photo_motion": ["zoom_in", "zoom_out", "pan_left",
                             "pan_right", "pan_up", "pan_down"],
            "text_animation": ["pop", "bounce", "slide_up",
                               "typewriter", "word_by_word", "glow"],
            "background_fx": ["confetti", "stars", "shapes",
                              "pulse", "gradient_shift"],
            "transition_style": ["zoom_punch", "whip_pan",
                                 "cube_flip", "page_turn", "fade"],
            "note": ("Animation default ON hai taaki video "
                     "sad/static na lage; bolkar bhi -- "
                     "\"animation tez karo\", \"bounce animation "
                     "lagao\", \"animation band karo\"."),
        },
        "editing_rulebook": rulebook_summary(),
        "three_d_effects": ["parallax_3d", "perspective_tilt", "orbit_3d",
                            "cube_flip", "page_turn", "perspective_zoom",
                            "3d_text"],
        "three_d_note": ("Ye 3D effect/animation hai. Asal 3D character "
                         "generation is product ke andar nahi hai — wo "
                         "bahari video model mangta hai."),
        "blender": blender_status(),
    }


@router.post("/projects/{project_id}/auto-editor", status_code=201)
async def run_auto_editor(
    project_id: uuid.UUID,
    body: AutoEditorRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> Dict[str, Any]:
    key = normalize_key(idempotency_key)
    endpoint = "auto-editor"
    replay = await claim_or_replay(
        db,
        user_id=current_user.id,
        endpoint=endpoint,
        key=key,
        fingerprint=request_fingerprint(
            {"project_id": str(project_id), "body": body.model_dump(mode="json")}
        ),
    )
    if replay is not None:
        return replay
    try:
        result = await _run_auto_editor_impl(project_id, body, current_user, db)
    except Exception:
        await release_claim(db, user_id=current_user.id, endpoint=endpoint, key=key)
        raise
    await complete_claim(
        db, user_id=current_user.id, endpoint=endpoint, key=key,
        response_status=201, response=result,
    )
    return result


async def queue_render_for_result(db, current_user, project_id, result, render_mode):
    """Queue preview/export render for a built timeline and stamp the
    result dict with render_job_id/render_status. Shared by the
    auto-editor endpoint and catalog-template apply so both return the
    same shape (the template path used to skip rendering entirely)."""
    result["render_job_id"] = None
    result["render_status"] = None
    if render_mode != "none":
        from app.api.rendering import _queue_admission
        from app.workers.dispatch import (
            RenderDispatchError, dispatch_export_render, dispatch_preview_render,
        )
        timeline_id = uuid.UUID(result["timeline_id"])
        try:
            if render_mode == "export":
                from sqlalchemy import select as _select
                from app.models import RenderPreset
                from app.services.export_service import get_export_service
                # Aspect-matching preset: vertical instruction must export
                # vertical, not the landscape default.
                want = {"9:16": (1080, 1920), "16:9": (1920, 1080),
                        "1:1": (1080, 1080), "4:5": (1080, 1350)}.get(
                            result.get("aspect_ratio") or "", (1920, 1080))
                presets = (await db.execute(_select(RenderPreset))).scalars().all()
                if not presets:
                    # Fresh/unseeded DB (startup seeding skipped or not yet
                    # run): seed defaults lazily instead of failing the
                    # whole Video Banao apply with "preset not found".
                    from app.services.render_presets import (
                        ensure_default_render_presets,
                    )
                    await ensure_default_render_presets()
                    presets = (await db.execute(
                        _select(RenderPreset))).scalars().all()
                preset = min(presets, key=lambda pr: (
                    abs(pr.width / pr.height - want[0] / want[1]),
                    abs(pr.width - want[0]))) if presets else None
                svc = get_export_service()
                async with _queue_admission(db, current_user.id):
                    job = await svc.create_export_job(
                        project_id=project_id, timeline_id=timeline_id,
                        user_id=current_user.id,
                        preset_id=preset.id if preset else None)
                if not job.success:
                    raise HTTPException(status_code=400, detail=job.error)
                dispatch = await dispatch_export_render(
                    timeline_id, job.render_job.id, job.render_job.preset_id,
                    fallback_factory=lambda: svc.execute_export_render(
                        job.render_job.id))
            else:
                from app.services.preview_service import get_preview_service
                svc = get_preview_service()
                async with _queue_admission(db, current_user.id):
                    job = await svc.create_preview_job(
                        project_id=project_id, timeline_id=timeline_id,
                        user_id=current_user.id)
                if not job.success:
                    raise HTTPException(status_code=400, detail=job.error)
                dispatch = await dispatch_preview_render(
                    timeline_id, job.render_job.id,
                    fallback_factory=lambda: svc.execute_preview_render(
                        job.render_job.id))
        except RenderDispatchError:
            raise HTTPException(
                status_code=503, detail="Render queue unavailable",
                headers={"Retry-After": "30"})
        result["render_job_id"] = str(job.render_job.id)
        result["render_status"] = "queued"
        result["dispatch"] = dispatch
    return result


async def _run_auto_editor_impl(
    project_id: uuid.UUID,
    body: AutoEditorRequest,
    current_user: User,
    db: AsyncSession,
) -> Dict[str, Any]:
    try:
        result = await build_auto_edit(
            db, current_user, project_id=project_id,
            instruction=body.instruction,
            media_asset_ids=body.media_asset_ids,
            duration_seconds=body.duration_seconds,
            aspect_ratio=body.aspect_ratio,
            template_slug=body.template_slug,
            background=(body.background.to_cfg()
                        if body.background else None),
            background_scope=body.background_scope,
            background_slot=body.background_slot,
            background_asset_id=body.background_asset_id,
            animation=(body.animation.to_cfg()
                       if body.animation else None),
        )
    except AutoEditorError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    result = await queue_render_for_result(db, current_user, project_id, result, body.render)
    return result


class BlenderRequest(BaseModel):
    title: str = Field(default="3D Title", max_length=80)
    duration_seconds: float = Field(default=3.0, gt=0, le=30)


@router.post("/projects/{project_id}/auto-editor/blender")
async def blender_3d_render(
    project_id: uuid.UUID,
    body: BlenderRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Real 3D scene render via Blender headless (opt-in external route).

    Honest 501 when Blender is absent -- never a fake 3D claim.
    """
    from app.services.auto_editor_service import _owned_project
    try:
        await _owned_project(db, project_id, current_user)
    except AutoEditorError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    blender = resolve_blender()
    if not blender:
        raise HTTPException(status_code=501, detail={
            "message": "Blender is machine par installed nahi hai; asal 3D "
                       "scene render nahi ho sakta. 3D effect animation "
                       "(parallax/cube/3D text) auto-editor se chalega.",
            "blender": blender_status(),
        })
    out_dir = Path(settings.MEDIA_STORAGE_ROOT) / "blender" / str(project_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    script = out_dir / "scene.py"
    frames = max(1, int(body.duration_seconds * 24))
    script.write_text(
        "import bpy, math\n"
        "bpy.ops.object.select_all(action='SELECT')\n"
        "bpy.ops.object.delete()\n"
        f"bpy.ops.object.text_add(location=(0,0,0))\n"
        f"obj=bpy.context.object; obj.data.body={body.title!r}; obj.data.extrude=0.15\n"
        "bpy.ops.object.camera_add(location=(0,-8,2))\n"
        "bpy.context.scene.camera=bpy.context.object\n"
        "bpy.context.scene.render.engine='BLENDER_EEVEE_NEXT'\n"
        f"bpy.context.scene.frame_end={frames}\n"
        "for f in range(1, bpy.context.scene.frame_end+1):\n"
        "    obj.rotation_euler=(0,0,math.radians(360*(f-1)/max(1,bpy.context.scene.frame_end-1)))\n"
        "    obj.keyframe_insert(data_path='rotation_euler', frame=f)\n"
        f"bpy.context.scene.render.filepath={str(out_dir / 'frame_')!r}\n"
        "bpy.ops.render.render(animation=True)\n",
        encoding="utf-8")
    # Off the event loop: a synchronous subprocess here froze the whole
    # API (health checks included) for up to 600s per call (audit #13).
    # Still synchronous for the caller, hence 200 not 202.
    proc = await asyncio.to_thread(
        subprocess.run, [blender, "-b", "--python", str(script)],
        capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise HTTPException(status_code=502, detail={
            "message": "Blender render fail hua",
            "stderr_tail": proc.stderr[-500:]})
    return {"status": "rendered", "frames_dir": str(out_dir),
            "frames": frames, "title": body.title}
