"""Social Media AI API — reframing, platform specs, captions, hashtags, and optimization."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import Project, User
from app.models.phase4 import Timeline
from app.services.social_ai import get_social_ai_engine

router = APIRouter()

PLATFORMS = {
    "instagram_reels": {"width": 1080, "height": 1920, "fps": 30, "max_seconds": 90, "aspect": "9:16"},
    "tiktok":          {"width": 1080, "height": 1920, "fps": 30, "max_seconds": 180, "aspect": "9:16"},
    "youtube_shorts":  {"width": 1080, "height": 1920, "fps": 60, "max_seconds": 60,  "aspect": "9:16"},
    "twitter":         {"width": 1280, "height": 720,  "fps": 30, "max_seconds": 140, "aspect": "16:9"},
    "youtube":         {"width": 1920, "height": 1080, "fps": 30, "max_seconds": None, "aspect": "16:9"},
    "linkedin":        {"width": 1920, "height": 1080, "fps": 30, "max_seconds": 600, "aspect": "16:9"},
}


class ReframeRequest(BaseModel):
    timeline_id: str
    platform: str
    smart_crop: bool = True


class PlatformClipRequest(BaseModel):
    timeline_id: str
    platform: str


class SocialTextRequest(BaseModel):
    description: str = Field(..., min_length=1, max_length=5000)
    platform: str = "youtube"


@router.get("/platforms")
def list_platforms(current_user: User = Depends(get_current_user)):
    return {"platforms": PLATFORMS}


@router.post("/generate-caption")
async def generate_caption(
    body: SocialTextRequest,
    current_user: User = Depends(get_current_user),
):
    """Generate a platform-specific social caption."""
    caption = await get_social_ai_engine().generate_caption(body.description, body.platform)
    mode = "llm" if settings.LLM_ENABLED else "deterministic_formatter"
    return {"caption": caption, "platform": body.platform, "generation_mode": mode}


@router.post("/hashtags")
async def generate_hashtags(
    body: SocialTextRequest,
    current_user: User = Depends(get_current_user),
):
    """Generate relevant hashtags for the target social platform."""
    hashtags = await get_social_ai_engine().generate_hashtags(body.description, body.platform)
    mode = "llm" if settings.LLM_ENABLED else "keyword_extractor"
    return {"hashtags": hashtags, "platform": body.platform, "generation_mode": mode}


@router.post("/platform-optimize")
async def platform_optimize(
    body: SocialTextRequest,
    current_user: User = Depends(get_current_user),
):
    """Return concrete platform-specific editing and publishing tips."""
    tips = await get_social_ai_engine().platform_optimize(body.description, body.platform)
    mode = "llm" if settings.LLM_ENABLED else "platform_guidelines"
    return {"tips": tips, "platform": body.platform, "generation_mode": mode}


@router.post("/reframe")
async def reframe_for_platform(
    body: ReframeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return crop/scale metadata to reframe a timeline for a given platform."""
    platform = PLATFORMS.get(body.platform)
    if not platform:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown platform: {body.platform}. Choose from: {list(PLATFORMS.keys())}",
        )

    try:
        tl_uuid = UUID(str(body.timeline_id))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid timeline_id UUID") from exc

    result = await db.execute(
        select(Timeline)
        .join(Project, Project.id == Timeline.project_id)
        .where(Timeline.id == tl_uuid, Project.user_id == current_user.id)
    )
    timeline = result.scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    target_w, target_h = platform["width"], platform["height"]
    crop_center_x = 0.5
    if body.smart_crop and timeline.timeline_json:
        clips = timeline.timeline_json.get("clips", [])
        centers = [
            c.get("smart_crop_center_x", 0.5)
            for c in clips
            if c.get("smart_crop_center_x") is not None
        ]
        if centers:
            crop_center_x = sum(centers) / len(centers)

    source_w = timeline.timeline_json.get("output_settings", {}).get("width", 1920) if timeline.timeline_json else 1920
    source_h = timeline.timeline_json.get("output_settings", {}).get("height", 1080) if timeline.timeline_json else 1080

    if platform["aspect"] == "9:16":
        crop_w = int(source_h * 9 / 16)
        crop_x = int((source_w - crop_w) * crop_center_x)
        crop_x = max(0, min(crop_x, source_w - crop_w))
        ffmpeg_crop = f"crop={crop_w}:{source_h}:{crop_x}:0,scale={target_w}:{target_h}"
    else:
        ffmpeg_crop = (
            f"scale={target_w}:{target_h}"
            ":force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2,setsar=1")

    return {
        "platform": body.platform,
        "target_resolution": f"{target_w}x{target_h}",
        "aspect_ratio": platform["aspect"],
        "ffmpeg_vf": ffmpeg_crop,
        "crop_center_x": crop_center_x,
        "smart_crop_used": body.smart_crop,
        "max_duration_seconds": platform["max_seconds"],
        "fps": platform["fps"],
    }


@router.post("/clip-for-platform")
async def generate_platform_clip_params(
    body: PlatformClipRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the full render parameters needed to export for a platform."""
    platform = PLATFORMS.get(body.platform)
    if not platform:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {body.platform}")

    reframe = await reframe_for_platform(
        ReframeRequest(timeline_id=body.timeline_id, platform=body.platform),
        current_user,
        db,
    )

    return {
        "timeline_id": body.timeline_id,
        "platform": body.platform,
        "render_preset": {
            "width": platform["width"],
            "height": platform["height"],
            "fps": platform["fps"],
            "crf": 20,
            "audio_bitrate": "128k",
            "vf_filter": reframe["ffmpeg_vf"],
        },
        "max_duration_seconds": platform["max_seconds"],
    }


class AutoShortsRequest(BaseModel):
    timeline_id: str
    platform: str = "youtube_shorts"
    max_clips: int = Field(3, ge=1, le=10)
    max_seconds: int = Field(45, ge=5, le=180)
    title_hint: str = "Highlight"


@router.post("/auto-shorts")
async def slice_auto_shorts(
    body: AutoShortsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Automatically slice an owned timeline into short-form publishable segments."""
    try:
        tl_uuid = UUID(str(body.timeline_id))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid timeline_id UUID") from exc

    timeline = (
        await db.execute(
            select(Timeline)
            .join(Project, Project.id == Timeline.project_id)
            .where(Timeline.id == tl_uuid, Project.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if not timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    reframe = await reframe_for_platform(
        ReframeRequest(timeline_id=body.timeline_id, platform=body.platform),
        current_user,
        db,
    )
    shorts = await get_social_ai_engine().generate_auto_shorts(
        timeline.timeline_json,
        platform=body.platform,
        max_clips=body.max_clips,
        max_seconds=body.max_seconds,
        title_hint=body.title_hint,
    )
    for item in shorts:
        item["ffmpeg_vf"] = reframe["ffmpeg_vf"]
    return {
        "timeline_id": str(timeline.id),
        "platform": body.platform,
        "shorts": shorts,
        "count": len(shorts),
    }
