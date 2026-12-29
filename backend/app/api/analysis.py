from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User, AnalysisJob, MediaAsset, Project, VideoShot, VideoScene, Keyframe, TranscriptSegment, AudioAnalysis
from app.services.media_analysis import get_media_analysis_service
from app.services.analysis_job import get_analysis_job_service

router = APIRouter()


async def get_media_asset(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MediaAsset:
    """Get media asset and verify ownership."""
    result = await db.execute(
        select(MediaAsset)
        .join(Project)
        .where(
            MediaAsset.id == media_id,
            Project.user_id == current_user.id,
        )
    )
    media = result.scalar_one_or_none()
    if not media:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media asset not found",
        )
    return media


# Analysis job endpoints
@router.post(
    "/media/{media_id}/analyze",
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_analysis(
    media_id: UUID,
    analysis_types: List[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Start analysis for a media asset."""
    # Verify media ownership
    media = await get_media_asset(media_id, db, current_user)
    
    service = get_media_analysis_service()
    result = await service.analyze_media(media_id, analysis_types)
    
    return {
        "media_asset_id": str(media_id),
        "jobs_created": len(result.get("jobs", {})),
        "jobs": result.get("jobs", {}),
    }


@router.get(
    "/media/{media_id}/analysis",
)
async def get_analysis_status(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get analysis status for a media asset."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    service = get_media_analysis_service()
    return await service.get_analysis_status(media_id)


@router.get(
    "/media/{media_id}/analysis/results",
)
async def get_analysis_results(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all analysis results for a media asset."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    service = get_media_analysis_service()
    return await service.get_analysis_results(media_id)


# Shots endpoints
@router.get(
    "/media/{media_id}/shots",
)
async def get_shots(
    media_id: UUID,
    skip: int = Query(0, ge=0, le=100000),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all shots for a media asset."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    result = await db.execute(
        select(VideoShot)
        .where(VideoShot.media_asset_id == media_id)
        .order_by(VideoShot.shot_index)
        .offset(skip)
        .limit(limit)
    )
    shots = result.scalars().all()
    
    return {
        "media_asset_id": str(media_id),
        "shots": [
            {
                "id": str(s.id),
                "start_time": s.start_time,
                "end_time": s.end_time,
                "duration": s.duration,
                "shot_index": s.shot_index,
                "detection_method": s.detection_method,
                "confidence": s.confidence,
            }
            for s in shots
        ],
    }


@router.get(
    "/media/{media_id}/shots/{shot_id}",
)
async def get_shot(
    media_id: UUID,
    shot_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get a specific shot."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    result = await db.execute(
        select(VideoShot).where(
            VideoShot.id == shot_id,
            VideoShot.media_asset_id == media_id,
        )
    )
    shot = result.scalar_one_or_none()
    if not shot:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shot not found",
        )
    
    return {
        "id": str(shot.id),
        "start_time": shot.start_time,
        "end_time": shot.end_time,
        "duration": shot.duration,
        "shot_index": shot.shot_index,
        "detection_method": shot.detection_method,
        "confidence": shot.confidence,
    }


# Scenes endpoints
@router.get(
    "/media/{media_id}/scenes",
)
async def get_scenes(
    media_id: UUID,
    skip: int = Query(0, ge=0, le=100000),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all scenes for a media asset."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    result = await db.execute(
        select(VideoScene)
        .where(VideoScene.media_asset_id == media_id)
        .order_by(VideoScene.scene_index)
        .offset(skip)
        .limit(limit)
    )
    scenes = result.scalars().all()
    
    return {
        "media_asset_id": str(media_id),
        "scenes": [
            {
                "id": str(s.id),
                "start_time": s.start_time,
                "end_time": s.end_time,
                "duration": s.end_time - s.start_time,
                "scene_index": s.scene_index,
                "label": s.label,
                "description": s.description,
                "confidence": s.confidence,
                "detection_method": s.detection_method,
            }
            for s in scenes
        ],
    }


@router.get(
    "/media/{media_id}/scenes/{scene_id}",
)
async def get_scene(
    media_id: UUID,
    scene_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get a specific scene."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    result = await db.execute(
        select(VideoScene).where(
            VideoScene.id == scene_id,
            VideoScene.media_asset_id == media_id,
        )
    )
    scene = result.scalar_one_or_none()
    if not scene:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scene not found",
        )
    
    return {
        "id": str(scene.id),
        "start_time": scene.start_time,
        "end_time": scene.end_time,
        "duration": scene.end_time - scene.start_time,
        "scene_index": scene.scene_index,
        "label": scene.label,
        "description": scene.description,
        "confidence": scene.confidence,
        "detection_method": scene.detection_method,
    }


# Keyframes endpoints
@router.get(
    "/media/{media_id}/keyframes",
)
async def get_keyframes(
    media_id: UUID,
    skip: int = Query(0, ge=0, le=100000),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all keyframes for a media asset."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    # Keyframe has no shot_index column; derive it from the related shot
    # (outer join so keyframes without a shot still list, with None).
    result = await db.execute(
        select(Keyframe, VideoShot.shot_index)
        .outerjoin(VideoShot, Keyframe.shot_id == VideoShot.id)
        .where(Keyframe.media_asset_id == media_id)
        .order_by(Keyframe.timestamp)
        .offset(skip)
        .limit(limit)
    )
    rows = result.all()

    return {
        "media_asset_id": str(media_id),
        "keyframes": [
            {
                "id": str(k.id),
                "timestamp": k.timestamp,
                "frame_index": k.frame_index,
                "storage_key": k.storage_key,
                "width": k.width,
                "height": k.height,
                "shot_id": str(k.shot_id) if k.shot_id else None,
                "shot_index": shot_index,
            }
            for k, shot_index in rows
        ],
    }


# Transcript endpoints
@router.get(
    "/media/{media_id}/transcript",
)
async def get_transcript(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get transcript for a media asset."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    result = await db.execute(
        select(TranscriptSegment)
        .where(TranscriptSegment.media_asset_id == media_id)
        .order_by(TranscriptSegment.start_time)
    )
    transcript = result.scalars().all()
    
    return {
        "media_asset_id": str(media_id),
        "transcript": [
            {
                "id": str(t.id),
                "start_time": t.start_time,
                "end_time": t.end_time,
                "text": t.text,
                "confidence": t.confidence,
                "speaker_id": t.speaker_id,
                "language": t.language,
            }
            for t in transcript
        ],
    }


# Audio analysis endpoint
@router.get(
    "/media/{media_id}/audio",
)
async def get_audio_analysis(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get audio analysis for a media asset."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    # Latest row wins: tolerate duplicate rows left by pre-fix re-runs
    # instead of raising MultipleResultsFound.
    result = await db.execute(
        select(AudioAnalysis)
        .where(AudioAnalysis.media_asset_id == media_id)
        .order_by(AudioAnalysis.created_at.desc())
        .limit(1)
    )
    audio = result.scalars().first()
    
    if not audio:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audio analysis not found. Run audio analysis first.",
        )
    
    return {
        "media_asset_id": str(media_id),
        "audio": {
            "has_audio": audio.has_audio,
            "audio_streams": audio.audio_streams,
            "sample_rate": audio.sample_rate,
            "channels": audio.channels,
            "codec": audio.codec,
            "bitrate": audio.bitrate,
            "duration": audio.duration,
        } if audio else None,
    }


# Analysis job endpoints
@router.get(
    "/media/{media_id}/jobs",
)
async def get_analysis_jobs(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all analysis jobs for a media asset."""
    # Verify media ownership
    await get_media_asset(media_id, db, current_user)
    
    service = get_analysis_job_service()
    jobs = await service.get_jobs_for_media(media_id)
    
    return {
        "media_asset_id": str(media_id),
        "jobs": [
            {
                "id": str(job.id),
                "analysis_type": job.analysis_type.value,
                "status": job.status.value,
                "progress": job.progress,
                "started_at": job.started_at.isoformat() if job.started_at else None,
                "completed_at": job.completed_at.isoformat() if job.completed_at else None,
                "error_message": job.error_message,
            }
            for job in jobs
        ],
    }


@router.post(
    "/jobs/{job_id}/retry",
)
async def retry_analysis_job(
    job_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retry a failed analysis job."""
    # Verify job ownership through media asset
    result = await db.execute(
        select(AnalysisJob)
        .join(MediaAsset)
        .join(Project)
        .where(
            AnalysisJob.id == job_id,
            Project.user_id == current_user.id,
        )
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Analysis job not found",
        )
    
    if job.status != "failed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only retry failed jobs",
        )
    
    service = get_analysis_job_service()
    success = await service.retry_job(job_id)
    
    return {
        "job_id": str(job_id),
        "retry_success": success,
    }


# ---------------------------------------------------------------------------
# Subtitle generation endpoints
# ---------------------------------------------------------------------------

import os as _os
from fastapi.responses import PlainTextResponse as _PlainTextResponse


@router.post(
    "/generate-subtitles/{media_id}",
    status_code=status.HTTP_200_OK,
    summary="Generate SRT subtitles for a media asset",
)
async def generate_subtitles(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Transcribe audio from a media asset and save SRT subtitles.

    1. Resolves the media file path from the database record.
    2. Calls ``transcribe_video`` from the video_engine speech module.
    3. Persists the SRT to ``media/projects/{project_id}/subtitles/{media_id}.srt``.
    4. Returns the SRT path and segment list.
    """
    from app.core.config import settings
    from app.services.storage import get_storage_service
    from video_engine.audio.speech import transcribe_video

    media = await get_media_asset(media_id, db, current_user)

    video_path = get_storage_service().get_path(media.storage_key)
    if not _os.path.exists(video_path):
        fallback_path = _os.path.join(settings.MEDIA_STORAGE_ROOT, media.storage_key)
        if _os.path.exists(fallback_path):
            video_path = fallback_path
        else:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Media file not found on disk",
            )

    project_id = str(media.project_id)
    srt_dir = _os.path.join(settings.MEDIA_STORAGE_ROOT, "projects", project_id, "subtitles")
    _os.makedirs(srt_dir, exist_ok=True)
    srt_path = _os.path.join(srt_dir, f"{media_id}.srt")

    # Run transcription (async, non-blocking)
    result = await transcribe_video(video_path=video_path, srt_output_path=srt_path)

    if result["status"] == "failed":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result.get("error", "Transcription failed"),
        )

    if result["status"] == "unavailable":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=result.get("error", "Speech recognition library not available"),
        )

    return {
        "media_asset_id": str(media_id),
        "srt_path": result["srt_path"],
        "language": result.get("language"),
        "segment_count": len(result["segments"]),
        "segments": result["segments"],
    }


@router.get(
    "/subtitles/{media_id}",
    response_class=_PlainTextResponse,
    summary="Return raw SRT subtitle content for a media asset",
)
async def get_subtitles(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return the raw SRT file content for a media asset.

    The caller receives the SRT file as plain text (``text/plain``).
    Returns 404 if subtitles have not been generated yet.
    """
    from app.core.config import settings
    from app.models.analysis import TranscriptSegment
    from video_engine.audio.speech import _format_srt_time

    media = await get_media_asset(media_id, db, current_user)
    project_id = str(media.project_id)

    candidate_paths = [
        _os.path.join(settings.MEDIA_STORAGE_ROOT, "projects", project_id, "subtitles", f"{media_id}.srt"),
        _os.path.join("media", "projects", project_id, "subtitles", f"{media_id}.srt"),
    ]
    for srt_path in candidate_paths:
        if _os.path.exists(srt_path):
            with open(srt_path, "r", encoding="utf-8") as f:
                return f.read()

    # Fallback: synthesize SRT from persisted DB transcript segments
    segs = (
        await db.execute(
            select(TranscriptSegment)
            .where(TranscriptSegment.media_asset_id == media.id)
            .order_by(TranscriptSegment.start_time.asc())
        )
    ).scalars().all()
    if not segs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subtitles not found. Call POST /generate-subtitles/{media_id} first.",
        )

    blocks = []
    for idx, seg in enumerate(segs, 1):
        blocks.append(
            f"{idx}\n{_format_srt_time(float(seg.start_time))} --> {_format_srt_time(float(seg.end_time))}\n{seg.text}\n"
        )
    return "\n".join(blocks)
