import hashlib
import logging
import uuid
from pathlib import Path
from uuid import UUID

from fastapi import BackgroundTasks, APIRouter, Depends, File, Header, HTTPException, Request, UploadFile, status, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import db_error_http_exception, get_db
from app.core.dependencies import get_current_user
from app.core.idempotency import (
    claim_or_replay,
    complete_claim,
    normalize_key,
    release_claim,
    request_fingerprint,
)
from app.models import MediaAsset, MediaStatus, MediaType, Project, User
from pydantic import BaseModel

from app.schemas import MediaAssetResponse, MediaAssetListResponse
from app.services import media_pipeline as _pipeline
from app.services.storage import get_storage_service

router = APIRouter()

logger = logging.getLogger(__name__)


# Bounded background work lives in app.services.media_pipeline (semaphore-
# capped, deduplicated, restart-recoverable). These aliases keep the old
# names importable for load-hardening checks.

_PROXY_THUMBNAIL_SEMAPHORE = _pipeline.PROXY_SEMAPHORE
_ANALYSIS_SEMAPHORE = _pipeline.ANALYSIS_SEMAPHORE
_BACKGROUND_MAX_PENDING = settings.MEDIA_BACKGROUND_MAX_PENDING


async def get_project(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Project:
    """Get project and verify ownership."""
    query = select(Project).where(
        Project.id == project_id, Project.user_id == current_user.id
    )
    result = await db.execute(query)
    project = result.scalar_one_or_none()
    
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return project


# Supported media MIME types.  The extension is used only to select the
# media class; the stored bytes are still validated by FFprobe/decoders in
# the processing pipeline.
SUPPORTED_MEDIA_TYPES = {
    "video/mp4",
    "video/quicktime",
    "video/x-msvideo",
    "video/x-matroska",
    "video/webm",
    "video/x-flv",
    "video/mpeg",
    "video/3gpp",
    "video/3gpp2",
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
    "audio/mp4",
    "audio/ogg",
    "audio/webm",
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
}

EXTENSION_MEDIA_TYPES = {
    ".mp4": MediaType.VIDEO, ".mov": MediaType.VIDEO, ".avi": MediaType.VIDEO,
    ".mkv": MediaType.VIDEO, ".webm": MediaType.VIDEO, ".flv": MediaType.VIDEO,
    ".mpeg": MediaType.VIDEO, ".mpg": MediaType.VIDEO, ".3gp": MediaType.VIDEO,
    ".3g2": MediaType.VIDEO, ".mp3": MediaType.AUDIO, ".wav": MediaType.AUDIO,
    ".m4a": MediaType.AUDIO, ".ogg": MediaType.AUDIO, ".flac": MediaType.AUDIO,
    ".aac": MediaType.AUDIO, ".jpg": MediaType.IMAGE, ".jpeg": MediaType.IMAGE,
    ".png": MediaType.IMAGE, ".webp": MediaType.IMAGE, ".gif": MediaType.IMAGE,
}


# Upload cap is settings.MAX_UPLOAD_SIZE (single source of truth).


def validate_media_file(filename: str, content_type: str) -> tuple[MediaType, str]:
    """Validate media file: extension, MIME type, path traversal, filename safety."""
    # --- Path traversal protection ---
    safe_name = Path(filename).name  # strips any directory components
    if not safe_name or safe_name != safe_name.replace("..", "").lstrip("/\\"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid filename: path traversal detected",
        )

    ext = Path(safe_name).suffix.lower()
    media_type = EXTENSION_MEDIA_TYPES.get(ext)
    if media_type is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported media extension: {ext}",
        )

    # Browsers sometimes send application/octet-stream.  Accept that only
    # when the extension is known; reject a contradictory, known MIME type.
    if content_type and content_type != "application/octet-stream" and content_type not in SUPPORTED_MEDIA_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported MIME type: {content_type}")
    if content_type and content_type not in {"application/octet-stream", ""}:
        declared_type = content_type.split("/", 1)[0]
        if declared_type != media_type.value:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File extension and MIME type disagree")
    fallback_mime = {
        MediaType.VIDEO: "video/mp4",
        MediaType.AUDIO: "audio/mpeg",
        MediaType.IMAGE: "image/jpeg",
    }[media_type]
    return media_type, content_type or fallback_mime



# Extension -> acceptable magic-byte signatures. Declared MIME/extension
# alone let a text file named .mp4 in as "video" (M-2); the stored bytes
# must actually look like the claimed container. Returns the
# server-detected MIME, or None when the head matches nothing known.
def sniff_media_mime(head: bytes, ext: str) -> str | None:
    ext = ext.lower()
    if len(head) < 4:
        return None
    riff = head[:4] == b"RIFF" and len(head) >= 12
    ftyp = len(head) >= 12 and head[4:8] == b"ftyp"
    if ext == ".m4a":
        return "audio/mp4" if ftyp else None
    if ext in {".mp4", ".3gp", ".3g2"}:
        return "video/mp4" if ftyp else None
    if ext == ".mov":
        return "video/quicktime" if ftyp else None
    if ext == ".avi":
        return "video/x-msvideo" if riff and head[8:12] == b"AVI " else None
    if ext in {".mkv", ".webm"}:
        return ("video/x-matroska" if ext == ".mkv" else "video/webm") \
            if head[:4] == b"\x1a\x45\xdf\xa3" else None
    if ext == ".flv":
        return "video/x-flv" if head[:3] == b"FLV" else None
    if ext in {".mpeg", ".mpg"}:
        return "video/mpeg" if head[:4] in {b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3"} else None
    if ext == ".mp3":
        ok = head[:3] == b"ID3" or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
        return "audio/mpeg" if ok else None
    if ext == ".wav":
        return "audio/wav" if riff and head[8:12] == b"WAVE" else None
    if ext == ".ogg":
        return "audio/ogg" if head[:4] == b"OggS" else None
    if ext == ".flac":
        return "audio/flac" if head[:4] == b"fLaC" else None
    if ext == ".aac":
        ok = head[0] == 0xFF and head[1] & 0xF6 in {0xF0, 0xF2} or head[:4] == b"ADIF"
        return "audio/aac" if ok else None
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg" if head[:3] == b"\xff\xd8\xff" else None
    if ext == ".png":
        return "image/png" if head[:8] == b"\x89PNG\r\n\x1a\n" else None
    if ext == ".webp":
        return "image/webp" if riff and head[8:12] == b"WEBP" else None
    if ext == ".gif":
        return "image/gif" if head[:6] in {b"GIF87a", b"GIF89a"} else None
    return None


async def calculate_checksum(file_obj, chunk_size: int = 8192) -> str:
    """Calculate SHA-256 checksum of a file."""
    hasher = hashlib.sha256()
    while chunk := await file_obj.read(chunk_size):
        hasher.update(chunk)
    await file_obj.seek(0)
    return hasher.hexdigest()


@router.post(
    "/projects/{project_id}/media",
    response_model=MediaAssetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_media(
    project_id: UUID,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    """Upload a media file to a project.

    With an Idempotency-Key, a retry replays the first upload's asset
    instead of storing a duplicate.  The fingerprint is project +
    filename + content type (bytes are not hashed before streaming, so
    the key must identify one upload intent -- standard practice).
    """
    key = normalize_key(idempotency_key)
    endpoint = "media.upload"
    replay = await claim_or_replay(
        db,
        user_id=current_user.id,
        endpoint=endpoint,
        key=key,
        fingerprint=request_fingerprint(
            {
                "project_id": str(project_id),
                "filename": file.filename or "",
                "content_type": file.content_type or "",
            }
        ),
    )
    if replay is not None:
        return replay
    try:
        media_asset = await _upload_media_impl(
            project_id, background_tasks, file, db, current_user
        )
    except Exception:
        await release_claim(db, user_id=current_user.id, endpoint=endpoint, key=key)
        raise
    await complete_claim(
        db,
        user_id=current_user.id,
        endpoint=endpoint,
        key=key,
        response_status=201,
        response=MediaAssetResponse.model_validate(media_asset).model_dump(mode="json"),
    )
    return media_asset


async def _upload_media_impl(
    project_id: UUID,
    background_tasks: BackgroundTasks,
    file: UploadFile,
    db: AsyncSession,
    current_user: User,
):
    # Verify project ownership
    project = await get_project(project_id, db, current_user)
    
    # Validate file
    media_type, mime_type = validate_media_file(file.filename or "", file.content_type or "")
    
    # Optimized Zero-Copy Streaming Upload (Fixes RAM spikes)
    import aiofiles
    
    file_size = 0
    hasher = hashlib.sha256()
    
    # Generate unique storage key
    ext = Path(file.filename or "").suffix.lower()
    storage_key = f"projects/{project_id}/{uuid.uuid4()}{ext}"
    storage = get_storage_service()
    final_file_path = storage.get_path(storage_key)
    import os
    os.makedirs(os.path.dirname(final_file_path), exist_ok=True)

    # Write to a private temporary sibling and publish atomically only after
    # the complete byte stream and checksum have been accepted.  A cancelled
    # upload can therefore never become renderable media.
    temporary_file_path = f"{final_file_path}.uploading"
    head = b""
    try:
        async with aiofiles.open(temporary_file_path, "wb") as out_file:
            while chunk := await file.read(1024 * 1024):  # 1 MB chunks: fewer syscalls, still bounded RAM
                if len(head) < 16:
                    head = (head + chunk)[:16]
                file_size += len(chunk)
                if file_size > settings.MAX_UPLOAD_SIZE:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"File too large. Maximum size: {settings.MAX_UPLOAD_SIZE} bytes",
                    )
                hasher.update(chunk)
                await out_file.write(chunk)
        if file_size == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Empty file upload rejected",
            )
        detected_mime = sniff_media_mime(head, ext)
        if detected_mime is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File content does not match its media extension",
            )
        mime_type = detected_mime  # server-detected, never client-declared
        os.replace(temporary_file_path, final_file_path)
    except Exception:
        try:
            os.remove(temporary_file_path)
        except FileNotFoundError:
            pass
        raise
            
    checksum = hasher.hexdigest()
    
    # Create MediaAsset record
    media_asset = MediaAsset(
        project_id=project_id,
        original_filename=file.filename,
        storage_key=storage_key,
        media_type=media_type,
        mime_type=mime_type,
        file_size=file_size,
        checksum=checksum,
        status=MediaStatus.UPLOADED,
    )
    db.add(media_asset)
    try:
        await db.commit()
        await db.refresh(media_asset)
    except Exception as exc:
        await db.rollback()
        # Compensating cleanup: file was published before commit, so a
        # failed commit must not leave an orphan (M-3).
        try:
            storage.delete(storage_key)
        except Exception:
            logger.warning("orphan cleanup failed for %s", storage_key)
        raise db_error_http_exception(exc, "media upload") from exc
    
    # Queue bounded, deduplicated processing (analysis + proxy/thumbnail).
    # If the server restarts before this finishes, startup recovery
    # requeues the media from its UPLOADED/PROCESSING status -- no
    # delete + re-upload needed.
    _pipeline.enqueue_media_processing(media_asset.id)
    
    return media_asset


@router.get(
    "/projects/{project_id}/media",
    response_model=MediaAssetListResponse,
)
async def list_media(
    project_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List media assets for a project."""
    # Verify project ownership
    project = await get_project(project_id, db, current_user)
    
    query = (
        select(MediaAsset)
        .where(MediaAsset.project_id == project_id)
        .order_by(MediaAsset.created_at.desc(), MediaAsset.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    media_assets = result.scalars().all()
    
    count_query = select(func.count(MediaAsset.id)).where(MediaAsset.project_id == project_id)
    count_result = await db.execute(count_query)
    total = count_result.scalar_one()

    return {
        "media_assets": media_assets,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get(
    "/media/{media_id}",
    response_model=MediaAssetResponse,
)
async def get_media(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get a specific media asset."""
    query = select(MediaAsset).where(MediaAsset.id == media_id)
    result = await db.execute(query)
    media = result.scalar_one_or_none()
    
    if not media:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media asset not found",
        )
        
    # Verify ownership through project
    await get_project(media.project_id, db, current_user)
    
    return media

@router.get("/media/{media_id}/stream")
async def stream_media(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from fastapi.responses import FileResponse
    from app.services.storage import get_storage_service
    
    query = select(MediaAsset).where(MediaAsset.id == media_id)
    result = await db.execute(query)
    media = result.scalar_one_or_none()
    if not media:
        raise HTTPException(status_code=404, detail="Media not found")
        
    # Authentication is handled by the bearer dependency.  Deliberately do
    # not accept access tokens in the URL: query strings leak into browser
    # history, proxy logs, and referrer headers.
    await get_project(media.project_id, db, current_user)
    
    storage = get_storage_service()
    path = storage.get_path(media.storage_key)
    import os
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File not found on disk")
    return FileResponse(path, media_type=media.mime_type or "video/mp4", headers={"Accept-Ranges": "bytes"})


def _sign_media_access(media_id: str, expires: int, kind: str = "source") -> str:
    import hmac
    msg = f"{media_id}:{kind}:{expires}".encode("utf-8")
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


@router.get("/media/{media_id}/signed-url")
async def create_signed_media_url(
    media_id: UUID,
    ttl_seconds: int = Query(300, ge=30, le=3600),
    kind: str = Query("source", pattern="^(source|proxy|thumbnail)$"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Issue a time-limited HMAC-SHA256 media URL without exposing JWT bearer tokens."""
    import time

    media = (
        await db.execute(select(MediaAsset).where(MediaAsset.id == media_id))
    ).scalar_one_or_none()
    if not media:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found")

    project = (
        await db.execute(select(Project).where(Project.id == media.project_id))
    ).scalar_one_or_none()
    if not project or project.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found")

    expires = int(time.time()) + ttl_seconds
    sig = _sign_media_access(str(media.id), expires, kind=kind)
    return {
        "media_id": str(media.id),
        "kind": kind,
        "expires_at": expires,
        "signed_url": f"{settings.API_V1_PREFIX}/media/{media.id}/signed?expires={expires}&kind={kind}&sig={sig}",
    }


@router.get("/media/{media_id}/signed")
async def stream_signed_media(
    media_id: UUID,
    request: Request,
    expires: int = Query(...),
    sig: str = Query(...),
    kind: str = Query("source", pattern="^(source|proxy|thumbnail)$"),
    db: AsyncSession = Depends(get_db),
):
    import hmac
    import os
    import time
    from fastapi.responses import FileResponse
    from app.core.security import is_jti_revoked, verify_token

    if int(time.time()) > expires:
        raise HTTPException(status_code=403, detail="Signed media URL has expired")
    expected = _sign_media_access(str(media_id), expires, kind=kind)
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(status_code=403, detail="Invalid media signature")

    media = (
        await db.execute(select(MediaAsset).where(MediaAsset.id == media_id))
    ).scalar_one_or_none()
    if not media:
        raise HTTPException(status_code=404, detail="Media not found")

    # If the caller presents an authenticated session/Bearer token, verify ownership
    auth_header = request.headers.get("authorization") or ""
    raw_token = (
        auth_header.split(" ", 1)[1].strip()
        if auth_header.lower().startswith("bearer ")
        else request.cookies.get("access_token")
    )
    if raw_token:
        payload = verify_token(raw_token)
        if not payload or not payload.get("sub"):
            raise HTTPException(status_code=403, detail="Invalid credentials for signed media")
        if payload.get("jti") and await is_jti_revoked(str(payload["jti"])):
            raise HTTPException(status_code=403, detail="Revoked credentials for signed media")
        proj = (
            await db.execute(select(Project).where(Project.id == media.project_id))
        ).scalar_one_or_none()
        if not proj or str(proj.user_id) != str(payload["sub"]):
            raise HTTPException(status_code=403, detail="Not authorized to access this media")
        owner = await db.get(User, proj.user_id)
        if owner is None or not owner.is_active or \
                int(payload.get("tv") or 0) != int(owner.token_version or 0):
            raise HTTPException(status_code=403, detail="Revoked credentials for signed media")

    if kind == "proxy":
        rel_key = f"projects/{media.project_id}/proxy/{media.id}_proxy.mp4"
        media_type = "video/mp4"
    elif kind == "thumbnail":
        rel_key = f"projects/{media.project_id}/thumbnails/{media.id}.jpg"
        media_type = "image/jpeg"
    else:
        rel_key = media.storage_key
        media_type = media.mime_type or "video/mp4"

    path = get_storage_service().get_path(rel_key)
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File not found on disk")
    return FileResponse(path, media_type=media_type, headers={"Accept-Ranges": "bytes"})

@router.delete(
    "/media/{media_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_media(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a media asset."""
    # Get media and verify ownership
    media = await get_media(media_id, db, current_user)
    storage_key = media.storage_key
    project_id, asset_id = str(media.project_id), str(media.id)

    # DB first: a commit failure must not leave a row pointing at a
    # deleted file. Files (incl. derivatives) go after commit; a failed
    # file delete is an orphan for cleanup, not a broken row (M-3).
    await db.delete(media)
    await db.commit()

    storage = get_storage_service()
    for key in (
        storage_key,
        f"projects/{project_id}/proxy/{asset_id}_proxy.mp4",
        f"projects/{project_id}/thumbnails/{asset_id}.jpg",
        f"projects/{project_id}/waveforms/{asset_id}.json",
    ):
        try:
            storage.delete(key)
        except Exception:
            logger.warning("media file cleanup failed for %s", key)
    return None


@router.get("/media/{media_id}/proxy-status")
async def get_proxy_status(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return authenticated signed proxy and thumbnail readiness URLs for a media asset."""
    import time

    query = select(MediaAsset).where(MediaAsset.id == media_id)
    result = await db.execute(query)
    media = result.scalar_one_or_none()
    if not media:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media asset not found",
        )
    await get_project(media.project_id, db, current_user)

    project_id = str(media.project_id)
    m_id = str(media.id)

    proxy_rel = f"projects/{project_id}/proxy/{m_id}_proxy.mp4"
    thumb_rel = f"projects/{project_id}/thumbnails/{m_id}.jpg"

    proxy_disk = Path(settings.MEDIA_STORAGE_ROOT) / proxy_rel
    thumb_disk = Path(settings.MEDIA_STORAGE_ROOT) / thumb_rel

    proxy_ready = proxy_disk.exists()
    thumb_ready = thumb_disk.exists()

    expires = int(time.time()) + 300
    proxy_url = (
        f"{settings.API_V1_PREFIX}/media/{m_id}/signed?expires={expires}&kind=proxy&sig={_sign_media_access(m_id, expires, 'proxy')}"
        if proxy_ready
        else None
    )
    thumbnail_url = (
        f"{settings.API_V1_PREFIX}/media/{m_id}/signed?expires={expires}&kind=thumbnail&sig={_sign_media_access(m_id, expires, 'thumbnail')}"
        if thumb_ready
        else None
    )

    return {
        "media_id": m_id,
        "proxy_ready": proxy_ready,
        "proxy_url": proxy_url,
        "thumbnail_url": thumbnail_url,
    }


async def extract_waveform_data(source_path: str, points_per_sec: int = 100) -> list[float]:
    """Sample amplitude data at points_per_sec using ffmpeg astats."""
    import asyncio
    import os
    import struct
    ffmpeg_path = settings.FFMPEG_PATH or os.getenv("FFMPEG_PATH", "ffmpeg") or "ffmpeg"

    cmd = [
        ffmpeg_path,
        "-y",
        "-i", str(source_path),
        "-vn",
        "-af", f"astats=metadata=1:reset=1,aresample={points_per_sec}",
        "-ac", "1",
        "-f", "f32le",
        "pipe:1",
    ]
    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await process.communicate()
    if process.returncode != 0:
        cmd_fb = [
            ffmpeg_path,
            "-y",
            "-i", str(source_path),
            "-vn",
            "-ar", str(points_per_sec),
            "-ac", "1",
            "-f", "f32le",
            "pipe:1",
        ]
        process_fb = await asyncio.create_subprocess_exec(
            *cmd_fb,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await process_fb.communicate()
        if process_fb.returncode != 0:
            return []

    floats_count = len(stdout) // 4
    if floats_count == 0:
        return []

    values = struct.unpack(f"<{floats_count}f", stdout[: floats_count * 4])
    return [round(min(1.0, max(0.0, abs(v))), 3) for v in values]


@router.get("/media/{media_id}/waveform")
async def get_media_waveform(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return waveform amplitude points sampled at 100 points/second."""
    import json
    import os
    query = select(MediaAsset).where(MediaAsset.id == media_id)
    result = await db.execute(query)
    media = result.scalar_one_or_none()
    if not media:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found")
    await get_project(media.project_id, db, current_user)

    storage = get_storage_service()
    source_path = storage.get_path(media.storage_key)
    if not os.path.exists(source_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found on disk")

    p_id = str(media.project_id)
    m_id = str(media.id)
    wf_cache_path = Path(settings.MEDIA_STORAGE_ROOT) / "projects" / p_id / "waveforms" / f"{m_id}.json"
    if wf_cache_path.exists():
        try:
            with open(wf_cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    waveform = await extract_waveform_data(source_path, points_per_sec=100)
    response_data = {
        "media_id": m_id,
        "points_per_second": 100,
        "duration": media.duration or (len(waveform) / 100.0 if waveform else 0.0),
        "waveform": waveform,
        "data": waveform,
    }

    try:
        wf_cache_path.parent.mkdir(parents=True, exist_ok=True)
        with open(wf_cache_path, "w", encoding="utf-8") as f:
            json.dump(response_data, f)
    except Exception:
        pass

    return response_data



# ============================================================
# Processing status / retry (batch polling for large uploads)
# ============================================================

@router.get("/media/{media_id}/processing-status")
async def get_processing_status(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Status + progress + proxy/thumbnail readiness for one media asset."""
    media = await get_media(media_id, db, current_user)
    return await _pipeline.processing_status(media)


@router.get("/projects/{project_id}/media/processing-status")
async def get_project_processing_status(
    project_id: UUID,
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """One poll for a whole batch upload instead of N per-file polls.
    Paginated (default 500) and status computed concurrently, not
    serially per row."""
    await get_project(project_id, db, current_user)
    rows = (
        await db.execute(
            select(MediaAsset)
            .where(MediaAsset.project_id == project_id)
            .order_by(MediaAsset.created_at.asc())
            .limit(limit).offset(offset)
        )
    ).scalars().all()
    import asyncio as _asyncio
    items = list(await _asyncio.gather(
        *(_pipeline.processing_status(media) for media in rows)))
    counts: dict[str, int] = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "project_id": str(project_id),
        "total": len(items),
        "counts_by_status": counts,
        "queue": _pipeline.pending_counts(),
        "media": items,
    }


@router.post("/media/{media_id}/retry-processing")
async def retry_processing(
    media_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Requeue FAILED/stuck media without delete + re-upload. Idempotent:
    already-queued media reports queued=false instead of double-running."""
    media = await get_media(media_id, db, current_user)
    if media.status == MediaStatus.READY:
        queued_derivatives = _pipeline.enqueue_derivatives(media)
        return {
            "media_id": str(media.id),
            "status": media.status.value,
            "queued": False,
            "derivatives_queued": queued_derivatives,
        }
    queued = _pipeline.enqueue_media_processing(media.id, force=True)
    return {
        "media_id": str(media.id),
        "status": media.status.value,
        "queued": queued,
        "derivatives_queued": [],
    }


# ============================================================
# Resumable chunked upload (see app.services.chunked_upload)
# ============================================================

class ChunkedUploadInit(BaseModel):
    filename: str
    content_type: str = ""
    total_size: int


class ChunkedUploadComplete(BaseModel):
    checksum: str | None = None


@router.post(
    "/projects/{project_id}/media/uploads",
    status_code=status.HTTP_201_CREATED,
)
async def init_chunked_upload(
    project_id: UUID,
    payload: ChunkedUploadInit,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Start a resumable upload session; returns upload_id + chunk_size."""
    from app.services import chunked_upload

    await get_project(project_id, db, current_user)
    media_type, mime_type = validate_media_file(payload.filename, payload.content_type)
    return chunked_upload.init_upload(
        project_id,
        filename=payload.filename,
        media_type=media_type,
        mime_type=mime_type,
        total_size=payload.total_size,
    )


@router.get("/projects/{project_id}/media/uploads/{upload_id}")
async def get_chunked_upload(
    project_id: UUID,
    upload_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Resume discovery: how many bytes the server already has."""
    from app.services import chunked_upload

    await get_project(project_id, db, current_user)
    return chunked_upload.get_upload_state(project_id, upload_id)


@router.put("/projects/{project_id}/media/uploads/{upload_id}/chunk")
async def put_chunked_upload_chunk(
    project_id: UUID,
    upload_id: str,
    request: Request,
    offset: int = Query(..., ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Append raw bytes at `offset`. Duplicate/overlapping retries are
    acknowledged without rewriting; a gap returns 409 + received_bytes."""
    from app.services import chunked_upload

    await get_project(project_id, db, current_user)
    # Stream with a running count and abort at the cap: request.body()
    # buffered the whole (potentially multi-GB) body before the check.
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > 64 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="Chunk too large (max 64 MB)")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length")
    chunks: list[bytes] = []
    total = 0
    async for piece in request.stream():
        total += len(piece)
        if total > 64 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Chunk too large (max 64 MB)")
        chunks.append(piece)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=400, detail="Empty chunk")
    return await chunked_upload.append_chunk(
        project_id, upload_id, offset=offset, data=data
    )


@router.post(
    "/projects/{project_id}/media/uploads/{upload_id}/complete",
    response_model=MediaAssetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def complete_chunked_upload(
    project_id: UUID,
    upload_id: str,
    payload: ChunkedUploadComplete | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Publish the assembled file as media and queue processing.
    Completing twice returns the same media asset."""
    from app.services import chunked_upload

    await get_project(project_id, db, current_user)
    media = await chunked_upload.complete_upload(
        db,
        project_id,
        upload_id,
        expected_checksum=payload.checksum if payload else None,
    )
    if media.status != MediaStatus.READY:
        _pipeline.enqueue_media_processing(media.id)
    return media


@router.delete(
    "/projects/{project_id}/media/uploads/{upload_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def abort_chunked_upload(
    project_id: UUID,
    upload_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services import chunked_upload

    await get_project(project_id, db, current_user)
    await chunked_upload.abort_upload(project_id, upload_id)
    return None
