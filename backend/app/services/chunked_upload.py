"""Resumable chunked uploads (local storage).

Protocol (see api/media.py):
  init    -> upload_id; server records filename/total_size in a sidecar JSON
  chunk   -> PUT raw bytes at an explicit offset; only the next expected
             offset extends the file, duplicate/overlapping retries are
             trimmed and acknowledged (idempotent), gaps get 409 + the
             authoritative received_bytes so the client can resume
  status  -> received_bytes/total_size (works after a server restart: state
             is the .part file size + sidecar JSON on disk, not memory)
  complete-> verify size (+ optional sha256), atomically publish, create the
             MediaAsset and queue processing; completing twice returns the
             same media asset
  abort   -> delete .part + sidecar

This replaces "one giant multipart POST; any interruption = start over"
for large files on flaky connections. Chunks stage on local disk; on complete the file is published through
the configured storage provider, so S3-compatible storage works too.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any, Optional

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import MediaAsset, MediaStatus, MediaType
from app.services.storage import get_storage_service

CHUNK_SIZE = 8 * 1024 * 1024  # recommended client chunk size

_locks: dict[str, asyncio.Lock] = {}


def _lock(upload_id: str) -> asyncio.Lock:
    lock = _locks.get(upload_id)
    if lock is None:
        lock = asyncio.Lock()
        _locks[upload_id] = lock
    return lock


class _FileLock:
    """Cross-process lock (flock) for multi-worker deploys on one volume.

    asyncio.Lock alone let two uvicorn workers append/complete the same
    upload concurrently (M-5). flock is advisory and released on close,
    so a crashed worker cannot wedge the session.
    """

    def __init__(self, lock_path: Path) -> None:
        self._path = lock_path
        self._fh: Optional[IO[str]] = None

    def _acquire(self) -> None:
        try:
            import fcntl
        except ImportError:  # non-POSIX dev host: asyncio lock still applies
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self._path, "a+")
        fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX)

    async def __aenter__(self) -> "_FileLock":
        # flock can block under contention: never on the event loop.
        await asyncio.to_thread(self._acquire)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._fh is not None:
            try:
                import fcntl

                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            self._fh.close()
            self._fh = None


_last_sweep_at: float = 0.0


def cleanup_stale_uploads(*, force: bool = False) -> int:
    """Delete chunked-upload sessions idle past the TTL (M-5).

    Abandoned .part files otherwise accumulate forever (disk fill).
    Throttled to hourly when called opportunistically from init.
    Returns the number of sessions removed.
    """
    global _last_sweep_at
    now_mono = time.monotonic()
    if not force and now_mono - _last_sweep_at < 3600:
        return 0
    _last_sweep_at = now_mono
    from app.services.storage import LocalStorageService

    root = Path(LocalStorageService().get_path("uploads"))
    if not root.is_dir():
        return 0
    cutoff = datetime.now(UTC) - timedelta(hours=settings.CHUNKED_UPLOAD_TTL_HOURS)
    removed = 0
    for meta_path in root.glob("*/*.json"):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            created = datetime.fromisoformat(str(meta.get("created_at")))
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
        except Exception:
            continue
        if created >= cutoff:
            continue
        part_path = meta_path.with_suffix(".part")
        part_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        _locks.pop(meta_path.stem, None)
        removed += 1
    return removed


def _paths(project_id: uuid.UUID, upload_id: str) -> tuple[Path, Path]:
    # upload_id is server-generated uuid4 hex; still validate shape so a
    # crafted id can never escape the uploads directory.
    try:
        uuid.UUID(upload_id)
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=404, detail="Upload session not found")
    # Staging is always local (resumable .part file); publishing on
    # complete goes through the configured provider (local or S3).
    from app.services.storage import LocalStorageService
    staging = LocalStorageService()
    part = Path(staging.get_path(f"uploads/{project_id}/{upload_id}.part"))
    meta = Path(staging.get_path(f"uploads/{project_id}/{upload_id}.json"))
    return part, meta


def _read_meta(meta_path: Path) -> dict[str, Any]:
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="Upload session not found")


def _write_meta(meta_path: Path, meta: dict[str, Any]) -> None:
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = meta_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta), encoding="utf-8")
    os.replace(tmp, meta_path)


def _received(part_path: Path) -> int:
    try:
        return part_path.stat().st_size
    except OSError:
        return 0


def _state(project_id: uuid.UUID, upload_id: str, meta: dict[str, Any],
           part_path: Path) -> dict[str, Any]:
    received = _received(part_path)
    completed = meta.get("completed_media_id")
    return {
        "upload_id": upload_id,
        "project_id": str(project_id),
        "filename": meta["filename"],
        "total_size": meta["total_size"],
        "received_bytes": received,
        "chunk_size": CHUNK_SIZE,
        "status": "completed" if completed else (
            "ready_to_complete" if received >= meta["total_size"] else "uploading"
        ),
        "media_id": completed,
    }


def init_upload(
    project_id: uuid.UUID,
    *,
    filename: str,
    media_type: MediaType,
    mime_type: str,
    total_size: int,
) -> dict[str, Any]:
    if total_size <= 0:
        raise HTTPException(status_code=400, detail="total_size must be positive")
    if total_size > settings.MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large. Maximum size: {settings.MAX_UPLOAD_SIZE} bytes",
        )
    cleanup_stale_uploads()
    upload_id = str(uuid.uuid4())
    part_path, meta_path = _paths(project_id, upload_id)
    part_path.parent.mkdir(parents=True, exist_ok=True)
    part_path.touch()
    meta = {
        "filename": Path(filename).name,
        "media_type": media_type.value,
        "mime_type": mime_type,
        "total_size": total_size,
        "completed_media_id": None,
        "created_at": datetime.now(UTC).isoformat(),
    }
    _write_meta(meta_path, meta)
    return _state(project_id, upload_id, meta, part_path)


def get_upload_state(project_id: uuid.UUID, upload_id: str) -> dict[str, Any]:
    part_path, meta_path = _paths(project_id, upload_id)
    return _state(project_id, upload_id, _read_meta(meta_path), part_path)


async def append_chunk(
    project_id: uuid.UUID, upload_id: str, *, offset: int, data: bytes
) -> dict[str, Any]:
    part_path, meta_path = _paths(project_id, upload_id)
    async with _lock(upload_id):
        return await _append_chunk_locked(project_id, upload_id, offset=offset, data=data)


async def _append_chunk_locked(
    project_id: uuid.UUID, upload_id: str, *, offset: int, data: bytes
) -> dict[str, Any]:
    part_path, meta_path = _paths(project_id, upload_id)
    async with _FileLock(meta_path.with_suffix(".lock")):
        meta = _read_meta(meta_path)
        if meta.get("completed_media_id"):
            raise HTTPException(status_code=409, detail="Upload already completed")
        received = _received(part_path)
        if offset < 0:
            raise HTTPException(status_code=400, detail="offset must be >= 0")
        if offset > received:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Chunk offset ahead of received bytes; resume from received_bytes",
                    "received_bytes": received,
                },
            )
        # Trim any already-received prefix: a retried chunk is a no-op ack.
        fresh = data[received - offset:] if offset < received else data
        if received + len(fresh) > meta["total_size"]:
            raise HTTPException(
                status_code=400,
                detail="Chunk exceeds declared total_size",
            )
        if fresh:
            def _write() -> None:
                with open(part_path, "r+b") as fh:
                    fh.seek(received)
                    fh.write(fresh)
                    fh.flush()
                    os.fsync(fh.fileno())

            await asyncio.to_thread(_write)
        return _state(project_id, upload_id, meta, part_path)


async def complete_upload(
    db: AsyncSession,
    project_id: uuid.UUID,
    upload_id: str,
    *,
    expected_checksum: Optional[str] = None,
) -> MediaAsset:
    part_path, meta_path = _paths(project_id, upload_id)
    async with _lock(upload_id):
        meta = _read_meta(meta_path)
        if meta.get("completed_media_id"):
            existing = await db.get(MediaAsset, uuid.UUID(meta["completed_media_id"]))
            if existing is not None:
                return existing
            raise HTTPException(status_code=409, detail="Upload completed but media was deleted")

        received = _received(part_path)
        if received != meta["total_size"]:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Upload incomplete",
                    "received_bytes": received,
                    "total_size": meta["total_size"],
                },
            )

        def _sha256() -> str:
            hasher = hashlib.sha256()
            with open(part_path, "rb") as fh:
                for block in iter(lambda: fh.read(1024 * 1024), b""):
                    hasher.update(block)
            return hasher.hexdigest()

        checksum = await asyncio.to_thread(_sha256)
        if expected_checksum and expected_checksum.lower() != checksum:
            raise HTTPException(
                status_code=422,
                detail="Checksum mismatch; re-upload the file",
            )

        ext = Path(meta["filename"]).suffix.lower()
        # Same magic-byte gate as direct upload (M-2): a renamed text
        # file must not become usable media via the chunked route.
        from app.api.media import sniff_media_mime

        with open(part_path, "rb") as fh:
            head = fh.read(16)
        detected_mime = sniff_media_mime(head, ext)
        if detected_mime is None:
            raise HTTPException(
                status_code=400,
                detail="File content does not match its media extension",
            )
        storage_key = f"projects/{project_id}/{uuid.uuid4()}{ext}"
        storage = get_storage_service()
        if hasattr(storage, "get_path") and type(storage).__name__ == "LocalStorageService":
            final_path = Path(storage.get_path(storage_key))
            final_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(part_path, final_path)
        else:
            # S3-compatible: stream staged file to object storage.
            # Keep .part until DB commit succeeds so a failed commit is
            # retryable instead of losing the upload (M-3).
            def _publish() -> None:
                with open(part_path, "rb") as fh:
                    storage.save(storage_key, fh)
            await asyncio.to_thread(_publish)

        media = MediaAsset(
            project_id=project_id,
            original_filename=meta["filename"],
            storage_key=storage_key,
            media_type=MediaType(meta["media_type"]),
            mime_type=detected_mime,
            file_size=meta["total_size"],
            checksum=checksum,
            status=MediaStatus.UPLOADED,
        )
        db.add(media)
        try:
            await db.commit()
            await db.refresh(media)
        except Exception:
            await db.rollback()
            # Compensate (M-3): unpublish so retry sees the intact .part
            # and no orphan final file/object remains.
            if type(storage).__name__ == "LocalStorageService":
                final_path = Path(storage.get_path(storage_key))
                if final_path.exists() and not part_path.exists():
                    os.replace(final_path, part_path)
            else:
                try:
                    storage.delete(storage_key)
                except Exception:
                    pass
            raise
        part_path.unlink(missing_ok=True)
        meta["completed_media_id"] = str(media.id)
        _write_meta(meta_path, meta)
        _locks.pop(upload_id, None)  # do not leak one lock per upload
        return media


async def abort_upload(project_id: uuid.UUID, upload_id: str) -> None:
    part_path, meta_path = _paths(project_id, upload_id)
    async with _lock(upload_id):
        meta = _read_meta(meta_path)
        if meta.get("completed_media_id"):
            raise HTTPException(status_code=409, detail="Upload already completed")
        part_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
    _locks.pop(upload_id, None)
