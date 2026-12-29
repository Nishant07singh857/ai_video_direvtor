"""Backup & Disaster Recovery Manager (P0.3 / Phase 49, Gap 2 rework).

Per-project backups are PROJECT-SCOPED: the archive contains only rows
reachable from that project (project row + FK closure: timelines, media
assets, analysis/effects/collaboration/render rows, ...), the media bytes,
and a SHA-256 manifest.  It never contains a whole-database dump, so one
user's backup cannot leak another user's data.  Restore applies the scoped
dump (inserting missing rows in FK order) in addition to rebuilding
project/media/timelines from the manifest.

A separate full-database ``pg_dump`` helper exists for operator disaster
recovery; it passes the password via the ``PGPASSWORD`` environment
variable, never as a command-line argument (visible in ``ps``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import uuid as _uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Dict, List, Optional, cast
from urllib.parse import unquote, urlparse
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


def _sha256_file(path: str) -> str:
    """Chunked file hash: a 5 GiB asset must not be read whole into RAM."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_ZIP_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


# Restore-side zip-bomb guards. A backup archive is attacker-influenceable
# input (crafted manifest/checksums are trivial to produce), so every entry
# is size-capped by role and read streamed -- never ``zf.read()`` unbounded
# into RAM. Caps are module-level so tests/operators can tighten them.
MAX_ZIP_ENTRIES = 10_000
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
MAX_DUMP_BYTES = 256 * 1024 * 1024
# Follows the operator upload cap so raising MAX_UPLOAD_SIZE does not
# make existing backups unrestorable (L-6); read dynamically below.
def _max_media_entry_bytes() -> int:
    # Module constant is the tighten-able cap (tests/operators); when it
    # is at its default, follow the operator upload cap instead.
    if MAX_MEDIA_ENTRY_BYTES < 5 * 1024 * 1024 * 1024:
        return int(MAX_MEDIA_ENTRY_BYTES)
    return max(int(settings.MAX_UPLOAD_SIZE), MAX_MEDIA_ENTRY_BYTES)


MAX_MEDIA_ENTRY_BYTES = 5 * 1024 * 1024 * 1024  # floor; see _max_media_entry_bytes
MAX_TOTAL_UNCOMPRESSED_BYTES = 20 * 1024 * 1024 * 1024
_ZIP_CHUNK_BYTES = 1024 * 1024


def _entry_cap(name: str, dump_name: str) -> int:
    if name == "manifest.json":
        return MAX_MANIFEST_BYTES
    if dump_name and name == dump_name:
        return MAX_DUMP_BYTES
    return _max_media_entry_bytes()


def _check_entry_name(name: str) -> None:
    """Reject absolute/traversal/backslash zip entry names."""
    if not name or name.startswith(("/", "\\")) or "\\" in name:
        raise HTTPException(status_code=400, detail=f"Backup archive has unsafe entry name: {name!r}")
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise HTTPException(status_code=400, detail=f"Backup archive has unsafe entry name: {name!r}")


def _read_entry_capped(zf: zipfile.ZipFile, name: str, cap: int) -> bytes:
    """Stream-read one entry, enforcing ``cap`` on declared AND actual size."""
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=f"Backup archive missing {name}") from exc
    if info.file_size > cap:
        raise HTTPException(
            status_code=400,
            detail=f"Backup entry {name} exceeds size limit ({info.file_size} > {cap} bytes)",
        )
    chunks: List[bytes] = []
    total = 0
    with zf.open(info, "r") as fh:
        while chunk := fh.read(_ZIP_CHUNK_BYTES):
            total += len(chunk)
            if total > cap:
                raise HTTPException(
                    status_code=400,
                    detail=f"Backup entry {name} exceeds size limit ({cap} bytes)",
                )
            chunks.append(chunk)
    return b"".join(chunks)


def _hash_entry_capped(zf: zipfile.ZipFile, name: str, cap: int) -> str:
    """Streamed SHA-256 of one entry under ``cap`` (no whole-entry RAM copy)."""
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=f"Backup archive missing {name}") from exc
    if info.file_size > cap:
        raise HTTPException(
            status_code=400,
            detail=f"Backup entry {name} exceeds size limit ({info.file_size} > {cap} bytes)",
        )
    hasher = hashlib.sha256()
    total = 0
    with zf.open(info, "r") as fh:
        while chunk := fh.read(_ZIP_CHUNK_BYTES):
            total += len(chunk)
            if total > cap:
                raise HTTPException(
                    status_code=400,
                    detail=f"Backup entry {name} exceeds size limit ({cap} bytes)",
                )
            hasher.update(chunk)
    return hasher.hexdigest()


# Scoped-dump restore denylist (S-2 defense-in-depth): account/global/
# transient tables must never be insertable from an archive, even a
# crafted one. Everything else is project-scoped by FK closure, and
# owner-ish columns are rewritten to the restoring user below.
_RESTORE_DENYLIST = {
    "users", "user_preferences", "organizations", "organization_members",
    "teams", "notifications", "idempotency_keys", "outbox_events",
    "error_events", "ai_error_events", "model_registry", "render_presets",
    "video_templates", "editor_decision_patterns", "content_calendar_entries",
    "error_to_learning_pipeline", "project_collaborators", "review_links",
    "project_locks", "collaborator_cursors",
}
_OWNER_COLUMNS = {"user_id", "owner_id", "created_by", "invited_by", "uploaded_by"}


class DatabaseBackupManager:
    """Creates portable verified ZIP backups (project-scoped row dump + project media + SHA-256 manifest) in private storage."""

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

    # -- scoped (per-project) dump -------------------------------------------
    @staticmethod
    def _serialize_value(value: Any) -> Any:
        import enum as _enum
        from datetime import date as _date

        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, UUID):
            return str(value)
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, _date):
            return value.isoformat()
        if isinstance(value, _enum.Enum):
            return value.value
        if isinstance(value, (bytes, bytearray)):
            return {"__bytes_b64__": base64.b64encode(bytes(value)).decode("ascii")}
        if isinstance(value, (list, dict)):
            return value
        return str(value)

    @staticmethod
    def _deserialize_value(column: Any, value: Any) -> Any:
        from datetime import date as _date

        if value is None:
            return None
        if isinstance(value, dict) and "__bytes_b64__" in value:
            return base64.b64decode(value["__bytes_b64__"])
        type_name = type(column.type).__name__.lower()
        if isinstance(value, str):
            if "uuid" in type_name:
                try:
                    return UUID(value)
                except ValueError:
                    return value
            if "datetime" in type_name:
                try:
                    return datetime.fromisoformat(value)
                except ValueError:
                    return value
            if type_name == "date":
                try:
                    return _date.fromisoformat(value)
                except ValueError:
                    return value
        return value

    async def _collect_project_rows(self, db: AsyncSession, project: Project) -> Dict[str, List[Dict[str, Any]]]:
        """FK-closure of rows belonging to ``project`` (never the whole DB).

        Starts from the project row, then repeatedly pulls rows whose FK
        points at an already-included row (project_id, media_asset_id,
        timeline_id, shot_id, ...).  Rows reachable only via ``users`` are
        not pulled in, so other users' data cannot leak into the archive.
        """
        from sqlalchemy import select as _select

        from app.core.database import Base
        import app.models  # noqa: F401 - register every mapped table

        included: Dict[str, Dict[Any, Dict[str, Any]]] = {}
        included_ids: Dict[str, set] = {}

        def _add(table_name: str, row: Dict[str, Any]) -> bool:
            pk = tuple(str(row.get(c)) for c in _pk_columns(table_name))
            bucket = included.setdefault(table_name, {})
            if pk in bucket:
                return False
            bucket[pk] = row
            for col in ("id",):
                if row.get(col) is not None:
                    included_ids.setdefault(table_name, set()).add(str(row[col]))
            return True

        def _pk_columns(table_name: str) -> List[str]:
            table = Base.metadata.tables[table_name]
            return [c.name for c in table.primary_key.columns] or ["id"]

        # Seed: the project row itself.
        proj_table = Base.metadata.tables["projects"]
        rows = (await db.execute(_select(proj_table).where(proj_table.c.id == project.id))).mappings().all()
        for r in rows:
            _add("projects", {k: self._serialize_value(v) for k, v in dict(r).items()})

        changed = True
        while changed:
            changed = False
            for table in Base.metadata.sorted_tables:
                if table.name == "projects":
                    continue
                fk_filters = []
                for col in table.columns:
                    for fk in col.foreign_keys:
                        ref_table = fk.column.table.name
                        if ref_table == "users":
                            continue  # never pull rows in via a user FK
                        ids = included_ids.get(ref_table)
                        if ids:
                            fk_filters.append((col, ref_table, list(ids)))
                for col, _ref, id_list in fk_filters:
                    # FK columns are UUID-typed; compare as UUID where possible.
                    coerced: List[Any] = []
                    for i in id_list:
                        try:
                            coerced.append(UUID(i))
                        except (ValueError, AttributeError):
                            coerced.append(i)
                    found = (
                        await db.execute(_select(table).where(col.in_(coerced)))
                    ).mappings().all()
                    for r in found:
                        row = {k: self._serialize_value(v) for k, v in dict(r).items()}
                        # Only keep rows actually tied to this project closure:
                        # the FK filter already guarantees that.
                        if _add(table.name, row):
                            changed = True
        return {name: list(bucket.values()) for name, bucket in included.items() if bucket}

    # -- full-database dump (operator DR only, NOT in per-project ZIPs) -------
    @staticmethod
    def dump_full_database_sql() -> str:
        """Whole-DB pg_dump for operator disaster recovery.

        Credentials go via the PGPASSWORD environment variable, never argv.
        """
        sync_url = (settings.DATABASE_URL_SYNC or "").strip()
        if not sync_url.startswith(("postgresql://", "postgres://")):
            raise RuntimeError("Full database dump requires a PostgreSQL DATABASE_URL_SYNC")
        pg_dump_bin = shutil.which("pg_dump")
        if not pg_dump_bin:
            raise RuntimeError("pg_dump binary is required for PostgreSQL backups (install postgresql-client)")
        parsed = urlparse(sync_url)
        env = dict(os.environ)
        if parsed.password:
            env["PGPASSWORD"] = unquote(parsed.password)
        argv = [
            pg_dump_bin, "--no-owner", "--no-privileges",
            "--host", parsed.hostname or "localhost",
            "--port", str(parsed.port or 5432),
            "--username", unquote(parsed.username or ""),
            "--dbname", (parsed.path or "/").lstrip("/"),
        ]
        # Stream to a temp file: capture_output held the whole dump in RAM.
        with tempfile.NamedTemporaryFile(
            "w+", suffix=".sql", delete=False, encoding="utf-8"
        ) as tmp:
            tmp_path = tmp.name
            proc = subprocess.run(
                argv, stdout=tmp, stderr=subprocess.PIPE, text=True,
                timeout=300, env=env)
        try:
            if proc.returncode != 0:
                raise RuntimeError(f"pg_dump failed: {proc.stderr.strip()}")
            return Path(tmp_path).read_text(encoding="utf-8")
        finally:
            os.unlink(tmp_path)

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
        # Unique suffix: second-resolution names overwrote each other.
        filename = f"project_{project.id}_{stamp}_{_uuid.uuid4().hex[:8]}.zip"
        dest = (self.backup_dir / filename).resolve()

        scoped_rows = await self._collect_project_rows(db, project)
        dump_name = "project_scoped_dump.json"
        checksums: Dict[str, str] = {}

        # Resolve+validate every source BEFORE opening the archive, so a
        # missing asset cannot leave a truncated zip behind (H-5).
        sources: List[tuple[Any, str]] = []
        for asset in assets:
            src_path = storage.get_path(asset.storage_key)
            if not src_path or not os.path.isfile(src_path):
                raise HTTPException(
                    status_code=500,
                    detail=f"Cannot create full backup: media file missing for asset {asset.id}",
                )
            sources.append((asset, src_path))

        def _write_archive() -> List[Dict[str, Any]]:
            """Streamed zip write (runs in a thread: compression of a
            multi-GB asset must not block the event loop or RAM)."""
            entries: List[Dict[str, Any]] = []
            tmp_dest = dest.with_name(f".{dest.name}.partial")
            try:
                with zipfile.ZipFile(tmp_dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    # Stream the JSON dump into the archive while hashing
                    # it; never materialise it in RAM (audit #14).
                    dump_hash = hashlib.sha256()
                    with zf.open(dump_name, "w") as entry:
                        class _HashingWriter:
                            def write(self, text: str) -> int:
                                data = text.encode("utf-8")
                                dump_hash.update(data)
                                entry.write(data)
                                return len(text)
                        json.dump(
                            {"scope": "project", "project_id": str(project.id),
                             "tables": scoped_rows},
                            _HashingWriter(), indent=2, default=str)  # type: ignore[arg-type]
                    checksums[dump_name] = dump_hash.hexdigest()
                    for asset, src_path in sources:
                        arc_name = f"media/{asset.storage_key}".replace("\\", "/")
                        hasher = hashlib.sha256()
                        size = 0
                        with open(src_path, "rb") as src, zf.open(arc_name, "w") as out:
                            while chunk := src.read(_ZIP_CHUNK_BYTES):
                                hasher.update(chunk)
                                size += len(chunk)
                                out.write(chunk)
                        digest = hasher.hexdigest()
                        checksums[arc_name] = digest
                        entries.append(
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
                                "file_size": size,
                            }
                        )
                    manifest = {
                        "schema": "ai-video-director-backup-v3",
                        "dump_scope": "project",
                        "scoped_tables": {name: len(rows) for name, rows in scoped_rows.items()},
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
                                "id": str(tl.id),
                                "version_number": tl.version_number,
                                "total_duration": float(tl.total_duration or 0.0),
                                "status": tl.status.value if hasattr(tl.status, "value") else str(tl.status),
                                "timeline_json": tl.timeline_json,
                            }
                            for tl in timelines
                        ],
                        "media_assets": entries,
                    }
                    zf.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))
                os.replace(tmp_dest, dest)  # atomic publish
            except BaseException:
                tmp_dest.unlink(missing_ok=True)
                raise
            return entries

        import asyncio

        media_entries = await asyncio.to_thread(_write_archive)
        self._prune_old_backups(project.id)
        return {
            "filename": filename,
            # No absolute server path in the API response (M-6).
            "size_bytes": dest.stat().st_size,
            "db_dump_file": dump_name,
            "dump_scope": "project",
            "scoped_rows_backed_up": sum(len(r) for r in scoped_rows.values()),
            "timelines_backed_up": len(timelines),
            "media_assets_backed_up": len(media_entries),
            "created_at": datetime.now(UTC).isoformat(),
        }

    def _prune_old_backups(self, project_id: UUID) -> None:
        """Retention: keep newest BACKUP_RETENTION_PER_PROJECT archives."""
        keep = max(1, int(settings.BACKUP_RETENTION_PER_PROJECT))
        archives = sorted(
            self.backup_dir.glob(f"project_{project_id}_*.zip"),
            key=lambda pth: pth.stat().st_mtime,
            reverse=True,
        )
        for stale in archives[keep:]:
            stale.unlink(missing_ok=True)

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
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > MAX_ZIP_ENTRIES:
                raise HTTPException(
                    status_code=400,
                    detail=f"Backup archive has too many entries ({len(infos)} > {MAX_ZIP_ENTRIES})",
                )
            names = [i.filename for i in infos]
            if len(set(names)) != len(names):
                raise HTTPException(status_code=400, detail="Backup archive has duplicate entries")
            total_uncompressed = 0
            for info in infos:
                _check_entry_name(info.filename)
                # Reject symlink entries (unix file type in external attrs).
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Backup archive entry is a symlink: {info.filename}",
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_TOTAL_UNCOMPRESSED_BYTES:
                    raise HTTPException(
                        status_code=400,
                        detail="Backup archive uncompressed size exceeds limit "
                               f"({MAX_TOTAL_UNCOMPRESSED_BYTES} bytes)",
                    )

            try:
                manifest = json.loads(
                    _read_entry_capped(zf, "manifest.json", MAX_MANIFEST_BYTES).decode("utf-8")
                )
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(status_code=400, detail="Backup archive corrupt: missing manifest.json") from exc
            if not isinstance(manifest, dict):
                raise HTTPException(status_code=400, detail="Backup archive corrupt: manifest is not an object")

            checksums = manifest.get("checksums") or {}
            if not isinstance(checksums, dict) or not checksums:
                raise HTTPException(status_code=400, detail="Backup archive corrupt: missing checksums")

            dump_name = str(manifest.get("db_dump_file") or "")
            for arc_path, expected_hash in checksums.items():
                _check_entry_name(str(arc_path))
                actual_hash = _hash_entry_capped(
                    zf, str(arc_path), _entry_cap(str(arc_path), dump_name)
                )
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
        # Owner is REQUIRED: the old check skipped verification when the
        # manifest omitted user_id, so a crafted archive with no owner
        # restored into any caller's account.
        if not proj_meta.get("user_id"):
            raise HTTPException(
                status_code=403,
                detail="Backup manifest has no owner (project.user_id); refusing restore",
            )
        if str(proj_meta["user_id"]) != str(user_id):
            raise HTTPException(status_code=403, detail="Backup belongs to another user")
        try:
            manifest_project_id = UUID(str(proj_meta.get("id")))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(
                status_code=400, detail="Backup manifest has no valid project id"
            ) from exc

        # Validate EVERY media entry before writing anything: storage_key
        # must live under this manifest project's own prefix (a crafted
        # manifest must not overwrite another project's media via
        # storage.save), archive_path must be exactly media/<storage_key>
        # as backup_project writes it, and the entry must be checksum-
        # covered. Any failure aborts with nothing written.
        media_items = manifest.get("media_assets") or []
        if not isinstance(media_items, list):
            raise HTTPException(status_code=400, detail="Backup manifest media_assets is not a list")
        checksums = manifest.get("checksums") or {}
        owned_prefix = f"projects/{manifest_project_id}/"
        for item in media_items:
            if not isinstance(item, dict):
                raise HTTPException(status_code=400, detail="Backup manifest media entry is not an object")
            storage_key = item.get("storage_key")
            archive_entry = item.get("archive_path")
            if not isinstance(storage_key, str) or not storage_key:
                raise HTTPException(
                    status_code=403,
                    detail="Backup media storage_key is outside the owning project",
                )
            _check_entry_name(storage_key)
            # Ownership: a projects/<uuid>/ key must be THIS manifest
            # project's. Legacy pre-project-scoping keys (e.g.
            # "media/clip.mp4") carry no project id, so they are allowed
            # only when no other user's asset row claims that key --
            # otherwise restore would overwrite their media bytes.
            scoped_key = re.match(r"^projects/([0-9a-fA-F-]{36})/", storage_key)
            if scoped_key and scoped_key.group(1).lower() != str(manifest_project_id).lower():
                raise HTTPException(
                    status_code=403,
                    detail="Backup media storage_key is outside the owning project",
                )
            if not storage_key.startswith(owned_prefix):
                claimed = (
                    await db.execute(
                        select(MediaAsset)
                        .join(Project, Project.id == MediaAsset.project_id)
                        .where(
                            MediaAsset.storage_key == storage_key,
                            Project.user_id != user_id,
                        )
                    )
                ).scalars().first()
                if claimed is not None:
                    raise HTTPException(
                        status_code=403,
                        detail="Backup media storage_key belongs to another user",
                    )
            if archive_entry != f"media/{storage_key}" or archive_entry not in checksums:
                raise HTTPException(
                    status_code=400,
                    detail="Backup media archive_path does not match its storage_key/checksum",
                )
            try:
                UUID(str(item.get("id")))
            except (ValueError, TypeError, AttributeError) as exc:
                raise HTTPException(
                    status_code=400, detail="Backup media entry has no valid id"
                ) from exc
            if not item.get("original_filename"):
                raise HTTPException(
                    status_code=400, detail="Backup media entry missing original_filename"
                )

        project = target_project
        if project is None and proj_meta.get("id"):
            orig_pid = UUID(str(proj_meta["id"]))
            project = (
                await db.execute(select(Project).where(Project.id == orig_pid))
            ).scalar_one_or_none()
        if project is not None and str(project.user_id) != str(user_id):
            # Manifest claimed the caller as owner but the live project row
            # belongs to someone else (crafted archive): never write into it.
            raise HTTPException(status_code=403, detail="Backup project belongs to another user")
        if project is None:
            orig_pid = manifest_project_id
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
        staged: List[tuple[str, str]] = []  # (staged_key, final_key)
        with zipfile.ZipFile(archive_path, "r") as zf:
            for item in media_items:
                asset_uuid = UUID(str(item["id"]))
                existing_asset = await db.get(MediaAsset, asset_uuid)
                if existing_asset is not None:
                    owner = await db.get(Project, existing_asset.project_id)
                    if owner is None or str(owner.user_id) != str(user_id) \
                            or existing_asset.storage_key != item["storage_key"]:
                        raise HTTPException(
                            status_code=403,
                            detail="Backup media asset belongs to another user/project",
                        )
                # Streamed, capped copy (spools to disk past 8 MiB) instead
                # of loading the whole media entry into RAM.
                media_size = 0
                with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as spool:
                    with zf.open(item["archive_path"], "r") as fh:
                        while chunk := fh.read(_ZIP_CHUNK_BYTES):
                            media_size += len(chunk)
                            if media_size > _max_media_entry_bytes():
                                raise HTTPException(
                                    status_code=400,
                                    detail="Backup media entry exceeds size limit "
                                           f"({_max_media_entry_bytes()} bytes)",
                                )
                            spool.write(chunk)
                    spool.seek(0)
                    # Stage beside the final key; swap only after the DB
                    # commit succeeds, so a failed restore cannot clobber
                    # current media bytes (M-3).
                    staged_key = f"{item['storage_key']}.restore-{_uuid.uuid4().hex[:8]}"
                    storage.save(staged_key, cast(BinaryIO, spool))
                    staged.append((staged_key, item["storage_key"]))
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
                            file_size=media_size,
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

        # Apply the project-scoped dump (Gap 2): insert rows that are missing
        # (analysis/effects/collaboration/render/... tables the old restore
        # silently lost), in FK order.  Legacy v2 archives carry a whole-DB
        # dump instead; applying that would clobber other users' data, so it
        # is explicitly NOT applied and reported as such.
        scoped_applied = 0
        scoped_skipped = 0
        dump_applied = False
        dump_note = "no scoped dump in archive"
        dump_name = manifest.get("db_dump_file") or ""
        if manifest.get("dump_scope") == "project" and dump_name:
            if dump_name not in checksums:
                raise HTTPException(
                    status_code=400, detail="Backup scoped dump is not checksum-covered"
                )
            with zipfile.ZipFile(archive_path, "r") as zf:
                scoped = json.loads(
                    _read_entry_capped(zf, dump_name, MAX_DUMP_BYTES).decode("utf-8")
                )
            from app.core.database import Base
            import app.models  # noqa: F401

            handled = {"projects", "media_assets", "timelines"} | _RESTORE_DENYLIST
            for table in Base.metadata.sorted_tables:
                if table.name in handled:
                    continue
                for row in scoped.get("tables", {}).get(table.name, []):
                    values = {
                        col.name: self._deserialize_value(col, row.get(col.name))
                        for col in table.columns
                        if col.name in row
                    }
                    if "project_id" in values and values["project_id"] is not None:
                        values["project_id"] = project.id
                    for owner_col in _OWNER_COLUMNS & values.keys():
                        if values[owner_col] is not None:
                            values[owner_col] = user_id
                    pk_cols = list(table.primary_key.columns)
                    if pk_cols:
                        cond = [c == values.get(c.name) for c in pk_cols]
                        exists = (
                            await db.execute(select(table).where(*cond))
                        ).first()
                        if exists is not None:
                            scoped_skipped += 1
                            continue
                    try:
                        async with db.begin_nested():
                            await db.execute(table.insert().values(**values))
                        scoped_applied += 1
                    except Exception:
                        # e.g. FK to a since-deleted user: skip + count, never
                        # silently claim full restore.
                        scoped_skipped += 1
            dump_applied = True
            dump_note = "project-scoped dump applied"
        elif dump_name:
            dump_note = (
                "legacy whole-database dump present but NOT applied "
                "(would clobber other projects); manifest restore only"
            )

        try:
            await db.commit()
        except Exception:
            for staged_key, _final in staged:
                try:
                    storage.delete(staged_key)
                except Exception:
                    pass
            raise
        for staged_key, final_key in staged:
            staged_path = Path(storage.get_path(staged_key))
            final_path = Path(storage.get_path(final_key))
            final_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged_path, final_path)
        return {
            "status": "restored",
            "project_id": str(project.id),
            "timelines_restored": restored_timelines,
            "media_assets_restored": restored_media,
            "scoped_rows_restored": scoped_applied,
            "scoped_rows_skipped": scoped_skipped,
            "dump_applied": dump_applied,
            "dump_note": dump_note,
            "backup": archive_path.name,
        }

    async def restore_project_timelines(
        self, db: AsyncSession, project: Project, filename: str
    ) -> Dict[str, Any]:
        return await self.restore_full_project(db, project.user_id, filename, target_project=project)
