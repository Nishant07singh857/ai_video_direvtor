import os
from fastapi import APIRouter, HTTPException, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from typing import Dict, Any, Optional
from uuid import UUID

from app.models import User, Project
from app.core.database import get_db
from app.core.timeline import normalize_timeline
from app.api.projects import get_current_user, get_project
from app.services.ai_director import get_ai_director_service, AIDirectorService

router = APIRouter()

def _validated_caption_segments(raw) -> list:
    """Return only real timed segments ({start,end,text}); drop anything else."""
    segments: list[dict] = []
    if not isinstance(raw, list):
        return segments
    for seg in raw:
        if not isinstance(seg, dict):
            continue
        text = str(seg.get("text") or "").strip()
        try:
            start = float(seg.get("start", seg.get("start_time")))
            end = float(seg.get("end", seg.get("end_time")))
        except (TypeError, ValueError):
            continue
        if text and end > start >= 0:
            item = {"start": round(start, 3), "end": round(end, 3), "text": text}
            if seg.get("media_asset_id"):
                item["media_asset_id"] = str(seg["media_asset_id"])
            segments.append(item)
    return sorted(segments, key=lambda x: x["start"])


def _segments_stored_on_timeline(tl_json: dict) -> list:
    raw_subtitles = tl_json.get("subtitles")
    subtitles: dict = raw_subtitles if isinstance(raw_subtitles, dict) else {}
    raw_metadata = tl_json.get("metadata")
    metadata: dict = raw_metadata if isinstance(raw_metadata, dict) else {}
    for candidate in (
        subtitles.get("segments"),
        tl_json.get("captions"),
        tl_json.get("transcript_segments"),
        metadata.get("transcript_segments"),
    ):
        segments = _validated_caption_segments(candidate)
        if segments:
            return segments
    return []


async def _segments_from_project_transcripts(db, project_id) -> list:
    """Real persisted TranscriptSegment rows for this project's media."""
    from sqlalchemy import select as _select
    from app.models import MediaAsset
    from app.models.analysis import TranscriptSegment

    rows = (
        await db.execute(
            _select(TranscriptSegment)
            .join(MediaAsset, TranscriptSegment.media_asset_id == MediaAsset.id)
            .where(MediaAsset.project_id == project_id)
            .order_by(TranscriptSegment.start_time.asc())
        )
    ).scalars().all()
    return _validated_caption_segments(
        [
            {
                "start": r.start_time,
                "end": r.end_time,
                "text": r.text,
                "media_asset_id": str(r.media_asset_id),
            }
            for r in rows
        ]
    )


class AIDirectorAnalyzeRequest(BaseModel):
    max_story_candidates: int = 5

@router.post("/projects/{project_id}/ai-director/analyze")
async def run_ai_director(
    project_id: UUID,
    request: AIDirectorAnalyzeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run the complete AI Director pipeline."""
    try:
        project = await get_project(project_id, db, current_user)
        service = get_ai_director_service()
        result = await service.run_full_pipeline(
            project_id=project_id,
            user_id=current_user.id,
            max_story_candidates=request.max_story_candidates,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/projects/{project_id}/ai-director/status")
async def get_ai_director_status(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get the status of the AI Director pipeline."""
    try:
        project = await get_project(project_id, db, current_user)
        service = get_ai_director_service()
        status_info = await service.get_pipeline_status(project_id)
        return status_info
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class AIPromptEditRequest(BaseModel):
    prompt: str
    timeline_id: Optional[UUID] = None

@router.post("/projects/{project_id}/ai-director/prompt")
async def edit_with_ai_prompt(
    project_id: UUID,
    request: AIPromptEditRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Rule-based prompt parser (legacy ai-director route) applying edit directives to the timeline.

    Deterministic keyword rules, not an LLM. Directives that need real
    analysis/transcription fail visibly when that data does not exist.
    """
    from sqlalchemy import select
    from app.models.phase4 import Timeline
    import re
    
    project = await get_project(project_id, db, current_user)
    
    # Get active timeline
    if request.timeline_id:
        result = await db.execute(select(Timeline).where(Timeline.id == request.timeline_id, Timeline.project_id == project_id))
    else:
        result = await db.execute(select(Timeline).where(Timeline.project_id == project_id).order_by(Timeline.created_at.desc()))
    timeline = result.scalars().first()
    
    if not timeline:
        raise HTTPException(status_code=404, detail="No timeline found for this project. Please create or generate a timeline first.")
        
    # Read every timeline through the canonical contract.  Older projects may
    # still contain a top-level ``clips`` array, but no new edit should write
    # that legacy shape back to storage.
    tl_json = normalize_timeline(timeline.timeline_json)
    user_prompt = request.prompt.lower()
    
    applied_actions = []
    
    # Color grade detection
    post_proc = dict(tl_json.get("post_processing") or {})
    if "vibrant" in user_prompt:
        post_proc["color_grade"] = "vibrant"
        post_proc["saturation"] = 1.3
        applied_actions.append("Applied vibrant color grade with enhanced saturation")
    elif "cinematic" in user_prompt or "film" in user_prompt:
        post_proc["color_grade"] = "cinematic"
        post_proc["contrast"] = 1.25
        post_proc["temperature"] = -10
        applied_actions.append("Applied cinematic film grade with cool shadows")
    elif "warm" in user_prompt:
        post_proc["color_grade"] = "warm"
        post_proc["temperature"] = 25
        applied_actions.append("Warmed up color temperature")
    elif "bw" in user_prompt or "black and white" in user_prompt or "monochrome" in user_prompt:
        post_proc["color_grade"] = "monochrome"
        post_proc["saturation"] = 0.0
        applied_actions.append("Converted to high-contrast black & white")
        
    # Effects & Filters detection
    effects = dict(tl_json.get("effects") or {})
    if "sharpen" in user_prompt:
        effects["sharpen"] = 60
        applied_actions.append("Added edge sharpening & clarity filter")
    if "blur" in user_prompt:
        effects["blur"] = 8
        applied_actions.append("Added cinematic Gaussian blur")
    if "vignette" in user_prompt:
        effects["vignette"] = 45
        applied_actions.append("Added dark cinematic vignette border")
    if "glow" in user_prompt or "bloom" in user_prompt:
        effects["glow"] = 50
        applied_actions.append("Added soft bloom glow")
    if effects:
        tl_json["effects"] = effects

    # Transitions detection
    for t_type in ["crossfade", "wipeleft", "wiperight", "slideup", "zoomin", "dissolve", "pixelize", "glitch", "fade"]:
        if t_type in user_prompt:
            tl_json["transition"] = {"type": t_type, "duration": 1.0}
            applied_actions.append(f"Applied {t_type.capitalize()} transition between scenes")
            break
    if "transition" in user_prompt and "transition" not in tl_json:
        tl_json["transition"] = {"type": "crossfade", "duration": 1.0}
        applied_actions.append("Applied smooth Crossfade transition")

    # Aspect Ratio & Format detection
    if "9:16" in user_prompt or "vertical" in user_prompt or "reel" in user_prompt or "shorts" in user_prompt or "tiktok" in user_prompt:
        tl_json["aspect_ratio"] = "9:16"
        tl_json["resolution_width"] = 1080
        tl_json["resolution_height"] = 1920
        applied_actions.append("Reframed project to 9:16 vertical (Shorts/Reels/TikTok)")
    elif "16:9" in user_prompt or "horizontal" in user_prompt or "widescreen" in user_prompt or "youtube" in user_prompt:
        tl_json["aspect_ratio"] = "16:9"
        tl_json["resolution_width"] = 1920
        tl_json["resolution_height"] = 1080
        applied_actions.append("Reframed project to 16:9 cinematic widescreen")
    elif "1:1" in user_prompt or "square" in user_prompt:
        tl_json["aspect_ratio"] = "1:1"
        tl_json["resolution_width"] = 1080
        tl_json["resolution_height"] = 1080
        applied_actions.append("Reframed project to 1:1 square feed format")

    # Chroma Key / Green Screen
    if "green screen" in user_prompt or "chroma" in user_prompt or "remove background" in user_prompt:
        tl_json["chromakey"] = {"enabled": True, "color": "#00FF00", "similarity": 0.3, "blend": 0.1}
        applied_actions.append("Enabled chroma key green screen removal")

    # Subtitles & Captions: only real timed transcript segments may become
    # captions. This endpoint does not transcribe; with no stored segments
    # it fails explicitly (501) instead of claiming captions were generated.
    if "subtitle" in user_prompt or "caption" in user_prompt or "subtitles" in user_prompt or "captions" in user_prompt:
        segments = _segments_stored_on_timeline(tl_json)
        source = "existing_timeline_transcript_segments"
        if not segments:
            segments = await _segments_from_project_transcripts(db, project_id)
            source = "existing_project_transcript_segments"
        if not segments:
            raise HTTPException(
                status_code=501,
                detail=(
                    "transcription_unavailable: no timed transcript segments "
                    "exist for this project, and transcription is not available "
                    "in this build, so no captions were generated"
                ),
            )
        style = "viral-yellow" if ("yellow" in user_prompt or "viral" in user_prompt) else "clean-box"
        tl_json["subtitles"] = {
            "enabled": True,
            "style": style,
            "position": "bottom",
            "fontSize": 28,
            "hasBox": True,
            "segments": segments,
            "segment_count": len(segments),
            "source": source,
        }
        tl_json["captions"] = segments
        applied_actions.append(
            f"Attached {len(segments)} existing timed transcript segment(s) "
            f"as captions with {style} style (no new transcription performed)"
        )

    # Speed Ramping detection
    if "2x" in user_prompt or "double speed" in user_prompt:
        tl_json["speed"] = 2.0
        applied_actions.append("Set playback speed to 2.0x (Fast Forward)")
    elif "slow motion" in user_prompt or "slow-mo" in user_prompt or "half speed" in user_prompt or "0.5x" in user_prompt:
        tl_json["speed"] = 0.5
        applied_actions.append("Set playback speed to 0.5x (Cinematic Slow-Mo)")
    elif "timelapse" in user_prompt or "hyperlapse" in user_prompt or "4x" in user_prompt:
        tl_json["speed"] = 4.0
        applied_actions.append("Set playback speed to 4.0x (Hyperlapse)")

    # Pacing / Duration detection.  Only video tracks are retimed; audio and
    # graphics retain their source timing.  Reflowing the video track avoids
    # leaving gaps after an energetic edit shortens a cut.
    video_clips = [
        clip
        for track in tl_json.get("tracks", [])
        if track.get("type") == "video"
        for clip in track.get("clips", [])
    ]
    if "fast" in user_prompt or "energetic" in user_prompt or "quick" in user_prompt:
        cursor = 0.0
        for clip in video_clips:
            duration = max(0.05, min(3.0, float(clip["timeline_duration"]) * 0.6))
            clip["timeline_start"] = cursor
            clip["timeline_duration"] = duration
            clip["timeline_end"] = cursor + duration
            cursor += duration
        applied_actions.append("Pacing increased: shortened cuts for high energy")
    elif "slow" in user_prompt or "calm" in user_prompt:
        cursor = 0.0
        for clip in video_clips:
            duration = max(0.05, float(clip["timeline_duration"]) * 1.4)
            clip["timeline_start"] = cursor
            clip["timeline_duration"] = duration
            clip["timeline_end"] = cursor + duration
            cursor += duration
        applied_actions.append("Pacing slowed: extended clip durations for calm aesthetic")

    # Computer Vision & Smart Auto-Reframe: only claim face detection when
    # a real visual analysis with detected faces exists.
    if "smart crop" in user_prompt or "reframe" in user_prompt or "face" in user_prompt or "speaker" in user_prompt:
        vis_analysis = tl_json.get("visual_analysis") or {}
        if not vis_analysis.get("shots"):
            from app.models import MediaAsset
            from app.services.storage import get_storage_service
            media_res = await db.execute(select(MediaAsset).where(MediaAsset.project_id == project_id).order_by(MediaAsset.created_at.asc()))
            media_item = media_res.scalars().first()
            m_path = None
            if media_item and media_item.storage_key:
                m_path = get_storage_service().get_path(media_item.storage_key)
            if not m_path:
                raise HTTPException(
                    status_code=501,
                    detail="smart_crop_unavailable: no analysed media is available for face-based reframing",
                )
            try:
                from video_engine.vision.visual_analyzer import get_visual_analyzer
                vis = await get_visual_analyzer().analyze_video(m_path)
            except Exception as exc:
                raise HTTPException(
                    status_code=501,
                    detail=f"smart_crop_unavailable: visual analysis failed: {exc}",
                ) from exc
            vis_analysis = vis.to_dict()
            tl_json["visual_analysis"] = vis_analysis
            tl_json["ai_vision_summary"] = vis.ai_vision_summary
            tl_json["recommended_smart_crop_center"] = vis.recommended_reframe_center
        shots = vis_analysis.get("shots") or []
        faces = sum(int(shot.get("faces_detected") or 0) for shot in shots if isinstance(shot, dict))
        rec_center = float(tl_json.get("recommended_smart_crop_center", 0.5))
        tl_json["smart_crop"] = {
            "enabled": True,
            "center_x": rec_center,
            "faces_detected": faces,
            "source": "computer_vision_analysis",
        }
        if faces:
            applied_actions.append(
                f"Applied smart crop at {rec_center*100:.1f}% width from computer-vision analysis ({faces} face detection(s))"
            )
        else:
            applied_actions.append(
                f"Applied center smart crop at {rec_center*100:.1f}% width; computer-vision analysis detected no faces"
            )

    # Blurry shot removal: really remove matching timeline clips, or say so.
    if "blurry" in user_prompt or "bad shot" in user_prompt or "remove bad" in user_prompt or "filter bad" in user_prompt:
        vis_analysis = tl_json.get("visual_analysis") or {}
        shots = vis_analysis.get("shots") or []
        if not shots:
            raise HTTPException(
                status_code=501,
                detail="blurry_shot_removal_unavailable: no computer-vision shot analysis exists for this timeline",
            )
        blurry_ranges = [
            (float(shot["start_time"]), float(shot["end_time"]))
            for shot in shots
            if isinstance(shot, dict)
            and shot.get("sharpness_label") == "blurry"
            and shot.get("start_time") is not None
            and shot.get("end_time") is not None
        ]
        if not blurry_ranges:
            applied_actions.append("Computer-vision analysis found no blurry shots; nothing removed")
        else:
            removed = 0
            for track in tl_json.get("tracks", []):
                if track.get("type") != "video":
                    continue
                kept = []
                for clip in track.get("clips", []):
                    c_start = float(clip.get("source_start") or 0.0)
                    c_end = float(clip.get("source_end") or c_start)
                    overlaps = any(c_start < b_end and c_end > b_start for b_start, b_end in blurry_ranges)
                    if overlaps:
                        removed += 1
                    else:
                        kept.append(clip)
                cursor = 0.0
                for clip in kept:
                    duration = float(clip.get("timeline_duration") or 0.0)
                    clip["timeline_start"] = cursor
                    clip["timeline_end"] = cursor + duration
                    cursor += duration
                track["clips"] = kept
            if removed:
                applied_actions.append(f"Removed {removed} timeline clip(s) overlapping blurry shots from computer-vision analysis")
            else:
                applied_actions.append("Blurry shots were analysed but no timeline clips matched them; nothing removed")

    if not applied_actions:
        raise HTTPException(
            status_code=422,
            detail=f"Unrecognised edit directive: '{request.prompt}'. Specify color grade, effects, transitions, aspect ratio, speed, crop, or subtitles.",
        )

    tl_json["post_processing"] = post_proc
    tl_json = normalize_timeline(tl_json)
    timeline.total_duration = float(tl_json.get("total_duration", 0.0))
    timeline.timeline_json = tl_json
    timeline.version_number += 1
    
    await db.commit()
    await db.refresh(timeline)
    
    return {
        "status": "success",
        "engine": "rule_based_prompt_parser",
        "message": ". ".join(applied_actions) + ".",
        "timeline_id": str(timeline.id),
        "timeline_json": timeline.timeline_json
    }

@router.get("/projects/{project_id}/ai-director/vision-analysis")
async def get_vision_analysis(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve Computer Vision insights (faces, A-Roll/B-Roll, sharpness, smart crop) for project media."""
    from sqlalchemy import select
    from app.models.phase4 import Timeline
    from app.models import MediaAsset
    from app.services.storage import get_storage_service
    
    project = await get_project(project_id, db, current_user)
    
    # Check if timeline has cached analysis
    tl_res = await db.execute(select(Timeline).where(Timeline.project_id == project_id).order_by(Timeline.created_at.desc()))
    timeline = tl_res.scalars().first()
    if timeline and timeline.timeline_json and timeline.timeline_json.get("visual_analysis"):
        return {
            "status": "cached",
            "summary": timeline.timeline_json.get("ai_vision_summary", ""),
            "analysis": timeline.timeline_json.get("visual_analysis"),
            "recommended_smart_crop_center": timeline.timeline_json.get("recommended_smart_crop_center", 0.5),
        }
        
    # Otherwise run on primary project media
    media_res = await db.execute(select(MediaAsset).where(MediaAsset.project_id == project_id).order_by(MediaAsset.created_at.asc()))
    media_item = media_res.scalars().first()
    if not media_item or not media_item.storage_key:
        raise HTTPException(status_code=404, detail="vision_analysis_unavailable: no media found for project")
        
    storage = get_storage_service()
    m_path = storage.get_path(media_item.storage_key)
    if not m_path or not os.path.exists(m_path):
        raise HTTPException(status_code=404, detail="vision_analysis_unavailable: media file not found on disk")

    try:
        from video_engine.vision.visual_analyzer import get_visual_analyzer
        analyzer = get_visual_analyzer()
        vis = await analyzer.analyze_video(m_path)
        
        # Cache in timeline if exists
        if timeline:
            tl_json = dict(timeline.timeline_json or {})
            tl_json["visual_analysis"] = vis.to_dict()
            tl_json["ai_vision_summary"] = vis.ai_vision_summary
            tl_json["recommended_smart_crop_center"] = vis.recommended_reframe_center
            timeline.timeline_json = tl_json
            await db.commit()
            
        return {
            "status": "computed",
            "summary": vis.ai_vision_summary,
            "analysis": vis.to_dict(),
            "recommended_smart_crop_center": vis.recommended_reframe_center,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Vision analysis failed: {str(e)}")



MOOD_STYLES: Dict[str, Dict[str, str]] = {
    "cinematic": {
        "pacing": "slow",
        "color_grade": "teal-orange",
        "transition": "dissolve",
        "music_tempo": "slow",
    },
    "energetic": {
        "pacing": "fast",
        "color_grade": "vibrant",
        "transition": "whip_pan",
        "music_tempo": "uptempo",
    },
    "calm": {
        "pacing": "relaxed",
        "color_grade": "pastel",
        "transition": "crossfade",
        "music_tempo": "ambient",
    },
    "dramatic": {
        "pacing": "variable",
        "color_grade": "high_contrast",
        "transition": "fade_black",
        "music_tempo": "building",
    },
    "documentary": {
        "pacing": "steady",
        "color_grade": "neutral",
        "transition": "cut",
        "music_tempo": "subtle",
    },
}


class StyleByMoodRequest(BaseModel):
    project_id: str
    mood: str


class CinematicReviewRequest(BaseModel):
    timeline_id: Optional[UUID] = None
    auto_apply: bool = False


@router.post("/projects/{project_id}/ai-director/cinematic-review")
async def run_cinematic_review(
    project_id: UUID,
    body: Optional[CinematicReviewRequest] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run Phase 19 formal cinematic reasoning (arc pacing, 30-deg jump cuts, J/L audio bridges)."""
    from sqlalchemy import select
    from app.models.phase4 import Timeline
    from app.services.cinematic_reasoning import get_cinematic_reasoning_engine

    await get_project(project_id, db, current_user)
    req = body or CinematicReviewRequest()

    if req.timeline_id:
        tl_res = await db.execute(
            select(Timeline).where(Timeline.id == req.timeline_id, Timeline.project_id == project_id)
        )
    else:
        tl_res = await db.execute(
            select(Timeline).where(Timeline.project_id == project_id).order_by(Timeline.created_at.desc())
        )
    timeline = tl_res.scalars().first()
    if not timeline:
        raise HTTPException(status_code=404, detail="Timeline not found for project")

    engine = get_cinematic_reasoning_engine()
    report = engine.analyze_timeline(timeline.timeline_json)
    updated_flag = False
    if req.auto_apply:
        improved = engine.apply_reasoning_fixes(timeline.timeline_json)
        timeline.timeline_json = improved
        timeline.version_number += 1
        await db.commit()
        await db.refresh(timeline)
        updated_flag = True

    return {
        "timeline_id": str(timeline.id),
        "version_number": timeline.version_number,
        "timeline_updated": updated_flag,
        **report,
    }


@router.post("/ai/style-by-mood")
async def style_by_mood(
    body: StyleByMoodRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Apply styling, color grade, pacing, and transitions to the project's latest timeline."""
    from sqlalchemy import select, update
    from app.models.phase4 import Timeline
    from app.models.rendering import RenderCache

    mood_key = body.mood.lower() if isinstance(body.mood, str) else body.mood
    if mood_key not in MOOD_STYLES:
        raise HTTPException(status_code=400, detail="Invalid mood")

    try:
        proj_uuid = UUID(str(body.project_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid project_id UUID") from exc

    await get_project(proj_uuid, db, current_user)
    tl_res = await db.execute(
        select(Timeline).where(Timeline.project_id == proj_uuid).order_by(Timeline.created_at.desc())
    )
    timeline = tl_res.scalars().first()
    if not timeline:
        return {
            "mood": body.mood,
            "style": MOOD_STYLES[mood_key],
            "applied": False,
            "reason": "No timeline found for project",
        }

    tl_json = normalize_timeline(timeline.timeline_json)
    tl_json["style"] = {"mood": mood_key, **MOOD_STYLES[mood_key]}
    timeline.timeline_json = tl_json
    timeline.version_number = (timeline.version_number or 0) + 1
    await db.execute(
        update(RenderCache).where(RenderCache.timeline_id == timeline.id).values(is_valid=False)
    )
    await db.commit()
    await db.refresh(timeline)

    return {
        "mood": body.mood,
        "style": MOOD_STYLES[mood_key],
        "timeline_id": str(timeline.id),
        "version_number": timeline.version_number,
        "applied": True,
    }


class SwarmRequest(BaseModel):
    # Accepted for forward compatibility; the swarm runs on the project's
    # own primary media, never on a caller-supplied filesystem path.
    max_story_candidates: int = 5


@router.post("/projects/{project_id}/ai-director/swarm")
async def run_ai_director_swarm(
    project_id: UUID,
    body: Optional[SwarmRequest] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run the LLM agent swarm (SwarmOrchestrator.run_swarm) for a project.

    Honest degradation, never fake clips:
    - LLM disabled/unconfigured -> 501 swarm_unavailable_llm_not_configured
      with an empty clip list and a pointer to the deterministic
      perception storyline pipeline (POST .../ai-director/analyze).
    - No project media file on disk -> 501 swarm_media_unavailable.
    - Swarm ran but selected no clips -> 502 with the agents' errors.
    - Otherwise 200 with the swarm timeline and its real status
      ("degraded" when some agents failed but real clips were selected).
    """
    from sqlalchemy import select

    from app.core.config import settings
    from app.models import MediaAsset

    await get_project(project_id, db, current_user)

    if not (settings.LLM_ENABLED and settings.LLM_API_URL and settings.LLM_MODEL):
        raise HTTPException(
            status_code=501,
            detail={
                "status": "degraded",
                "mode": "swarm_unavailable_llm_not_configured",
                "error": (
                    "swarm_unavailable: the agent swarm requires a configured "
                    "LLM (LLM_ENABLED=true, LLM_API_URL, LLM_MODEL); no clips "
                    "were generated. Use POST "
                    f"/projects/{project_id}/ai-director/analyze for the "
                    "deterministic perception-grounded storyline pipeline."
                ),
                "clips": [],
                "clip_count": 0,
            },
        )

    media = (
        await db.execute(
            select(MediaAsset)
            .where(MediaAsset.project_id == project_id)
            .order_by(MediaAsset.created_at.asc())
        )
    ).scalars().first()
    file_path = None
    if media is not None and media.storage_key:
        from app.services.storage import get_storage_service

        candidate_path = get_storage_service().get_path(media.storage_key)
        if candidate_path and os.path.exists(candidate_path):
            file_path = candidate_path
    if not file_path:
        raise HTTPException(
            status_code=501,
            detail={
                "status": "degraded",
                "mode": "swarm_media_unavailable",
                "error": (
                    "swarm_unavailable: no project media file is available on "
                    "disk for the swarm to analyse; no clips were generated."
                ),
                "clips": [],
                "clip_count": 0,
            },
        )

    from app.services.swarm_orchestrator import SwarmOrchestrator

    timeline_state = await SwarmOrchestrator().run_swarm(
        str(project_id), file_path=file_path
    )
    clips = [
        clip
        for track in timeline_state.get("tracks", [])
        for clip in track.get("clips", [])
    ]
    swarm_status = timeline_state.get("status") or ("degraded" if timeline_state.get("agents_failed") else "completed")
    if swarm_status == "failed" or not clips:
        raise HTTPException(
            status_code=502,
            detail={
                "status": "failed",
                "mode": "llm_swarm",
                "error": timeline_state.get("error") or (
                    "swarm_failed: no clips could be selected from real "
                    "analysis; see agent_errors"
                ),
                "agents_failed": timeline_state.get("agents_failed", []),
                "agent_errors": timeline_state.get("agent_errors", []),
                "clips": [],
                "clip_count": 0,
            },
        )
    return {
        "status": swarm_status,
        "mode": "llm_swarm",
        "project_id": str(project_id),
        "clip_count": len(clips),
        "agents_failed": timeline_state.get("agents_failed", []),
        "agent_errors": timeline_state.get("agent_errors", []),
        "timeline": timeline_state,
    }
