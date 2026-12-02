"""Backup & Disaster Recovery Manager (Phase 49): Project ZIP bundles & DB snapshots."""

from __future__ import annotations

import json
import os
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.timeline import TIMELINE_SCHEMA, normalize_timeline
from app.models.media import MediaAsset
from app.models.phase4 import Timeline, TimelineStatus
from app.models.project import Project


class DatabaseBackupManager:
    """Creates portable ZIP project backups and restores timelines safely."""

    def __init__(self, backup_dir: str | None = None) -> None:
        default_dir = Path(settings.MEDIA_STORAGE_ROOT).resolve() / "_backups"
        self.backup_dir = Path(backup_dir) if backup_dir else default_dir
        self.backup_dir.mkdir(parents=True, exist_ok=True)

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

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        filename = f"project_{project.id}_{stamp}.zip"
        dest = (self.backup_dir / filename).resolve()

        manifest = {
            "schema": "ai-video-director-backup-v1",
            "created_at": datetime.now(UTC).isoformat(),
            "project": {
                "id": str(project.id),
                "name": project.name,
                "description": project.description,
                "platform": project.platform,
            },
            "timelines": [
                {
                    "id": str(t.id),
                    "version_number": t.version_number,
                    "total_duration": t.total_duration,
                    "status": t.status.value if hasattr(t.status, "value") else str(t.status),
                    "timeline_json": t.timeline_json,
                }
                for t in timelines
            ],
            "media_assets": [
                {
                    "id": str(a.id),
                    "original_filename": a.original_filename,
                    "storage_key": a.storage_key,
                    "media_type": a.media_type.value if hasattr(a.media_type, "value") else str(a.media_type),
                    "duration": a.duration,
                    "file_size": a.file_size,
                }
                for a in assets
            ],
        }

        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))

        return {
            "filename": filename,
            "path": str(dest),
            "size_bytes": dest.stat().st_size,
            "timelines_backed_up": len(timelines),
            "media_assets_listed": len(assets),
            "created_at": manifest["created_at"],
        }

    def list_backups(self, project_id: UUID | None = None) -> List[Dict[str, Any]]:
        if not self.backup_dir.exists():
            return []
        prefix = f"project_{project_id}_" if project_id else "project_"
        items: List[Dict[str, Any]] = []
        for entry in sorted(self.backup_dir.glob(f"{prefix}*.zip"), reverse=True):
            st = entry.stat()
            items.append(
                {
                    "filename": entry.name,
                    "size_bytes": st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(),
                }
            )
        return items

    async def restore_project_timelines(
        self, db: AsyncSession, project: Project, filename: str
    ) -> Dict[str, Any]:
        safe_name = Path(filename).name
        target = (self.backup_dir / safe_name).resolve()
        try:
            target.relative_to(self.backup_dir.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid backup filename") from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Backup archive not found")

        with zipfile.ZipFile(target, "r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))

        existing_max = max(
            [
                t.version_number
                for t in (
                    await db.execute(select(Timeline).where(Timeline.project_id == project.id))
                ).scalars().all()
            ]
            or [0]
        )

        restored = 0
        for item in manifest.get("timelines", []):
            existing_max += 1
            canonical = normalize_timeline(item.get("timeline_json") or {"schema": TIMELINE_SCHEMA, "tracks": []})
            tl = Timeline(
                project_id=project.id,
                version_number=existing_max,
                timeline_json=canonical,
                total_duration=float(canonical.get("total_duration", 0.0)),
                status=TimelineStatus.DRAFT,
            )
            db.add(tl)
            restored += 1

        await db.commit()
        return {"status": "restored", "timelines_restored": restored, "backup": safe_name}
