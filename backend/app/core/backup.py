"""Backup & Disaster Recovery Manager (P0.3 / Phase 49): Full DB dump + verified media ZIP."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.timeline import TIMELINE_SCHEMA, normalize_timeline
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline, TimelineStatus
from app.models.project import Project
from app.services.storage import get_storage_service

logger = logging.getLogger(__name__)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DatabaseBackupManager:
    """Creates portable verified ZIP backups (DB dump + all project media + SHA-256 manifest) in private storage."""

    def __init__(self, backup_dir: str | None = None) -> None:
        self._explicit_dir = Path(backup_dir) if backup_dir else None

    @property
    def backup_dir(self) -> Path:
        root = self._explicit_dir or Path(settings.BACKUPS_ROOT).resolve()
        # Never place backups inside MEDIA_STORAGE_ROOT
        media_root = Path(settings.MEDIA_STORAGE_ROOT).resolve()
        try:
            root.resolve().relative_to(media_root)
            raise ValueError("BACKUPS_ROOT must not be located inside MEDIA_STORAGE_ROOT")
        except ValueError as exc:
            if "BACKUPS_ROOT must not" in str(exc):
                raise
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _dump_database_sql(self, project: Project, timelines: List[Timeline], assets: List[MediaAsset]) -> tuple[str, str]:
        """Generate a real database dump (pg_dump for Postgres or sqlite3 iterdump for SQLite)."""
        sync_url = (settings.DATABASE_URL_SYNC or "").strip()
        if sync_url.startswith(("postgresql://", "postgres://")):
            pg_dump_bin = shutil.which("pg_dump")
            if not pg_dump_bin:
                raise RuntimeError("pg_dump binary is required for PostgreSQL backups")
            proc = subprocess.run(
                [pg_dump_bin, "--no-owner", "--no-privileges", sync_url],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"pg_dump failed: {proc.stderr.strip()}")
            return "pg_dump.sql", proc.stdout

        if sync_url.startswith("sqlite:///"):
            raw_path = sync_url.replace("sqlite:///", "", 1)
            if raw_path and raw_path != ":memory:" and Path(raw_path).is_file():
                conn = sqlite3.connect(raw_path)
                try:
                    return "sqlite_dump.sql", "\n".join(conn.iterdump())
                finally:
                    conn.close()

        # In-memory / test SQLite fallback: serialize exact project/media/timeline SQL via sqlite3 :memory:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute(
                "CREATE TABLE backup_project (id TEXT PRIMARY KEY, user_id TEXT, name TEXT, description TEXT, platform TEXT)"
            )
            conn.execute(
                "CREATE TABLE backup_timelines (id TEXT PRIMARY KEY, project_id TEXT, version_number INTEGER, total_duration REAL, status TEXT, timeline_json TEXT)"
            )
            conn.execute(
                "CREATE TABLE backup_media (id TEXT PRIMARY KEY, project_id TEXT, original_filename TEXT, storage_key TEXT, mime_type TEXT, checksum TEXT, media_type TEXT, status TEXT, duration REAL, width INTEGER, height INTEGER, file_size INTEGER)"
            )
            conn.execute(
                "INSERT INTO backup_project VALUES (?, ?, ?, ?, ?)",
                (str(project.id), str(project.user_id), project.name, project.description, project.platform),
            )
            for t in timelines:
                st = t.status.value if hasattr(t.status, "value") else str(t.status)
                conn.execute(
                    "INSERT INTO backup_timelines VALUES (?, ?, ?, ?, ?, ?)",
                    (str(t.id), str(t.project_id), t.version_number, float(t.total_duration or 0.0), st, json.dumps(t.timeline_json)),
                )
            for a in assets:
                mt = a.media_type.value if hasattr(a.media_type, "value") else str(a.media_type)
                ms = a.status.value if hasattr(a.status, "value") else str(a.status)
                conn.execute(
                    "INSERT INTO backup_media VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (str(a.id), str(a.project_id), a.original_filename, a.storage_key, a.mime_type, a.checksum, mt, ms, a.duration, a.width, a.height, a.file_size),
                )
            return "sqlite_dump.sql", "\n".join(conn.iterdump())
        finally:
            conn.close()

    async def backup_project(self, db: AsyncSession, project: Project) -> Dict[str, Any]:
        timelines = (
            await db.execute(
                select(Timeline)
                .where(Timeline.project_id == project.id)
                .order_by(Timeline.version_number.asc())
            )
        ).scalars().all()
        assets = (
            await db.execute(
                select(MediaAsset).where(MediaAsset.project_id == project.id)
            )
        ).scalars().all()

        storage = get_storage_service()
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        filename = f"project_{project.id}_{stamp}.zip"
        dest = (self.backup_dir / filename).resolve()

        dump_name, dump_sql = self._dump_database_sql(project, list(timelines), list(assets))
        dump_bytes = dump_sql.encode("utf-8")

        checksums: Dict[str, str] = {dump_name: _sha256_bytes(dump_bytes)}
        media_entries: List[Dict[str, Any]] = []

        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(dump_name, dump_bytes)

            for asset in assets:
                src_path = storage.get_path(asset.storage_key)
                if not src_path or not os.path.isfile(src_path):
                    raise HTTPException(
                        status_code=500,
                        detail=f"Cannot create full backup: media file missing for asset {asset.id}",
                    )
                raw_bytes = Path(src_path).read_bytes()
                arc_name = f"media/{asset.storage_key}".replace("\\", "/")
                digest = _sha256_bytes(raw_bytes)
                checksums[arc_name] = digest
                zf.writestr(arc_name, raw_bytes)
                media_entries.append(
                    {
                        "id": str(asset.id),
                        "original_filename": asset.original_filename,
                        "storage_key": asset.storage_key,
                        "archive_path": arc_name,
                        "sha256": digest,
                        "mime_type": asset.mime_type,
                        "checksum": asset.checksum or digest,
                        "media_type": asset.media_type.value if hasattr(asset.media_type, "value") else str(asset.media_type),
                        "status": asset.status.value if hasattr(asset.status, "value") else str(asset.status),
                        "duration": asset.duration,
                        "width": asset.width,
                        "height": asset.height,
                        "file_size": len(raw_bytes),
                    }
                )

            manifest = {
                "schema": "ai-video-director-backup-v2",
                "created_at": datetime.now(UTC).isoformat(),
                "db_dump_file": dump_name,
                "checksums": checksums,
                "project": {
                    "id": str(project.id),
                    "user_id": str(project.user_id),
                    "name": project.name,
                    "description": project.description,
                    "platform": project.platform,
                },
                "timelines": [
                    {
                        "id": str(t.id),
                        "version_number": t.version_number,
                        "total_duration": float(t.total_duration or 0.0),
                        "status": t.status.value if hasattr(t.status, "value") else str(t.status),
                        "timeline_json": t.timeline_json,
                    }
                    for t in timelines
                ],
                "media_assets": media_entries,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))

        return {
            "filename": filename,
            "path": str(dest),
            "size_bytes": dest.stat().st_size,
            "db_dump_file": dump_name,
            "timelines_backed_up": len(timelines),
            "media_assets_backed_up": len(media_entries),
            "created_at": manifest["created_at"],
        }

    def list_backups(self, project_id: UUID | None = None) -> List[Dict[str, Any]]:
        bdir = self.backup_dir
        if not bdir.exists():
            return []
        prefix = f"project_{project_id}_" if project_id else "project_"
        items: List[Dict[str, Any]] = []
        for entry in sorted(bdir.glob(f"{prefix}*.zip"), reverse=True):
            st = entry.stat()
            items.append(
                {
                    "filename": entry.name,
                    "size_bytes": st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(),
                }
            )
        return items

    def _open_verified_manifest(self, filename: str) -> tuple[Path, Dict[str, Any]]:
        safe_name = Path(filename).name
        target = (self.backup_dir / safe_name).resolve()
        try:
            target.relative_to(self.backup_dir.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid backup filename") from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Backup archive not found")

        with zipfile.ZipFile(target, "r") as zf:
            try:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            except Exception as exc:
                raise HTTPException(status_code=400, detail="Backup archive corrupt: missing manifest.json") from exc

            checksums = manifest.get("checksums") or {}
            if not isinstance(checksums, dict) or not checksums:
                raise HTTPException(status_code=400, detail="Backup archive corrupt: missing checksums")

            for arc_path, expected_hash in checksums.items():
                try:
                    data = zf.read(arc_path)
                except KeyError as exc:
                    raise HTTPException(status_code=400, detail=f"Backup archive missing {arc_path}") from exc
                actual_hash = _sha256_bytes(data)
                if actual_hash != expected_hash:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Backup checksum verification failed for {arc_path}",
                    )
        return target, manifest

    async def restore_full_project(
        self,
        db: AsyncSession,
        user_id: UUID,
        filename: str,
        target_project: Optional[Project] = None,
    ) -> Dict[str, Any]:
        """Verify SHA-256 checksums, restore Project (if deleted), MediaAsset rows + file bytes, and Timelines."""
        archive_path, manifest = self._open_verified_manifest(filename)
        proj_meta = manifest.get("project") or {}
        if proj_meta.get("user_id") and str(proj_meta["user_id"]) != str(user_id):
            raise HTTPException(status_code=403, detail="Backup belongs to another user")

        project = target_project
        if project is None and proj_meta.get("id"):
            orig_pid = UUID(str(proj_meta["id"]))
            project = (
                await db.execute(select(Project).where(Project.id == orig_pid))
            ).scalar_one_or_none()
        if project is None:
            orig_pid = UUID(str(proj_meta["id"])) if proj_meta.get("id") else None
            project = Project(
                id=orig_pid,
                user_id=user_id,
                name=proj_meta.get("name") or "Restored Project",
                description=proj_meta.get("description"),
                platform=proj_meta.get("platform"),
            )
            db.add(project)
            await db.flush()

        storage = get_storage_service()
        restored_media = 0
        with zipfile.ZipFile(archive_path, "r") as zf:
            for item in manifest.get("media_assets", []):
                arc_path = item["archive_path"]
                media_bytes = zf.read(arc_path)
                storage.save(item["storage_key"], io.BytesIO(media_bytes))

                asset_uuid = UUID(str(item["id"]))
                existing_asset = await db.get(MediaAsset, asset_uuid)
                if existing_asset is None:
                    db.add(
                        MediaAsset(
                            id=asset_uuid,
                            project_id=project.id,
                            original_filename=item["original_filename"],
                            storage_key=item["storage_key"],
                            mime_type=item.get("mime_type") or "video/mp4",
                            checksum=item.get("checksum") or item["sha256"],
                            media_type=MediaType(item.get("media_type", "video")),
                            status=MediaStatus.READY,
                            duration=item.get("duration"),
                            width=item.get("width"),
                            height=item.get("height"),
                            file_size=len(media_bytes),
                        )
                    )
                restored_media += 1

        existing_max = max(
            [
                t.version_number
                for t in (
                    await db.execute(select(Timeline).where(Timeline.project_id == project.id))
                ).scalars().all()
            ]
            or [0]
        )

        restored_timelines = 0
        for item in manifest.get("timelines", []):
            tl_uuid = UUID(str(item["id"])) if item.get("id") else None
            if tl_uuid and (await db.get(Timeline, tl_uuid)) is not None:
                existing_max += 1
                tl_uuid = None
            ver_num = int(item.get("version_number") or (existing_max + 1)) if tl_uuid else existing_max + 1
            if existing_max < ver_num:
                existing_max = ver_num
            canonical = normalize_timeline(item.get("timeline_json") or {"schema": TIMELINE_SCHEMA, "tracks": []})
            db.add(
                Timeline(
                    id=tl_uuid,
                    project_id=project.id,
                    version_number=ver_num,
                    timeline_json=canonical,
                    total_duration=float(canonical.get("total_duration", 0.0)),
                    status=TimelineStatus.DRAFT,
                )
            )
            restored_timelines += 1

        await db.commit()
        return {
            "status": "restored",
            "project_id": str(project.id),
            "timelines_restored": restored_timelines,
            "media_assets_restored": restored_media,
            "backup": archive_path.name,
        }

    async def restore_project_timelines(
        self, db: AsyncSession, project: Project, filename: str
    ) -> Dict[str, Any]:
        return await self.restore_full_project(db, project.user_id, filename, target_project=project)
