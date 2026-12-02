"""Media Management Service (Phase 20): Bins, Tags, and Timecoded Markers."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media import MediaAsset
from app.models.media_management import (
    MediaAssetTag,
    MediaBin,
    MediaBinAsset,
    MediaMarker,
    MediaTag,
)
from app.models.project import Project


def _parse_uuid(value: str, label: str = "UUID") -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid {label}") from exc


class MediaManagementService:
    """Service layer for organizing project assets with nested bins, tags, and markers."""

    def get_info(self) -> Dict[str, str]:
        return {"status": "ok", "module": "media_management"}

    async def get_owned_asset(
        self, db: AsyncSession, asset_id: str, user_id: UUID
    ) -> MediaAsset:
        asset_uuid = _parse_uuid(asset_id, "media_id")
        stmt = (
            select(MediaAsset)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(MediaAsset.id == asset_uuid, Project.user_id == user_id)
        )
        asset = (await db.execute(stmt)).scalar_one_or_none()
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found")
        return asset

    async def list_bins(self, db: AsyncSession, project_id: UUID) -> List[Dict[str, Any]]:
        bins = (
            await db.execute(
                select(MediaBin)
                .where(MediaBin.project_id == project_id)
                .order_by(MediaBin.created_at.asc())
            )
        ).scalars().all()
        bin_ids = [b.id for b in bins]
        asset_map: Dict[str, List[str]] = {str(b.id): [] for b in bins}
        if bin_ids:
            links = (
                await db.execute(
                    select(MediaBinAsset).where(MediaBinAsset.bin_id.in_(bin_ids))
                )
            ).scalars().all()
            for link in links:
                asset_map[str(link.bin_id)].append(str(link.asset_id))

        return [
            {
                "id": str(b.id),
                "name": b.name,
                "parent_id": str(b.parent_id) if b.parent_id else None,
                "project_id": str(b.project_id),
                "media_ids": asset_map[str(b.id)],
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in bins
        ]

    async def get_project_overview(
        self, db: AsyncSession, project_id: UUID
    ) -> Dict[str, Any]:
        bins = await self.list_bins(db, project_id)
        assets = (
            await db.execute(select(MediaAsset.id).where(MediaAsset.project_id == project_id))
        ).scalars().all()
        asset_ids = list(assets)

        tags_by_asset: Dict[str, List[str]] = {str(aid): [] for aid in asset_ids}
        markers_by_asset: Dict[str, List[Dict[str, Any]]] = {str(aid): [] for aid in asset_ids}

        if asset_ids:
            tag_rows = (
                await db.execute(
                    select(MediaAssetTag.asset_id, MediaTag.name)
                    .join(MediaTag, MediaTag.id == MediaAssetTag.tag_id)
                    .where(MediaAssetTag.asset_id.in_(asset_ids))
                )
            ).all()
            for aid, tag_name in tag_rows:
                tags_by_asset.setdefault(str(aid), []).append(tag_name)

            markers = (
                await db.execute(
                    select(MediaMarker)
                    .where(MediaMarker.asset_id.in_(asset_ids))
                    .order_by(MediaMarker.timestamp.asc())
                )
            ).scalars().all()
            for m in markers:
                markers_by_asset.setdefault(str(m.asset_id), []).append(
                    {
                        "id": str(m.id),
                        "asset_id": str(m.asset_id),
                        "timestamp": m.timestamp,
                        "name": m.name,
                        "color": m.color,
                    }
                )

        return {
            "bins": bins,
            "tags_by_asset": tags_by_asset,
            "markers_by_asset": markers_by_asset,
        }

    async def create_bin(
        self,
        db: AsyncSession,
        project_id: UUID,
        name: str,
        parent_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise HTTPException(status_code=400, detail="Bin name cannot be empty")

        parent_uuid: Optional[UUID] = None
        if parent_id:
            parent_uuid = _parse_uuid(parent_id, "parent_id")
            parent_bin = (
                await db.execute(
                    select(MediaBin).where(
                        MediaBin.id == parent_uuid, MediaBin.project_id == project_id
                    )
                )
            ).scalar_one_or_none()
            if not parent_bin:
                raise HTTPException(status_code=404, detail="Parent bin not found")

        new_bin = MediaBin(name=clean_name, parent_id=parent_uuid, project_id=project_id)
        db.add(new_bin)
        await db.commit()
        await db.refresh(new_bin)
        return {
            "id": str(new_bin.id),
            "name": new_bin.name,
            "parent_id": str(new_bin.parent_id) if new_bin.parent_id else None,
            "project_id": str(new_bin.project_id),
            "media_ids": [],
            "created_at": new_bin.created_at.isoformat() if new_bin.created_at else None,
        }

    async def delete_bin(
        self, db: AsyncSession, project_id: UUID, bin_id: str
    ) -> None:
        bin_uuid = _parse_uuid(bin_id, "bin_id")
        target = (
            await db.execute(
                select(MediaBin).where(
                    MediaBin.id == bin_uuid, MediaBin.project_id == project_id
                )
            )
        ).scalar_one_or_none()
        if not target:
            raise HTTPException(status_code=404, detail="Bin not found")
        await db.delete(target)
        await db.commit()

    async def add_asset_to_bin(
        self, db: AsyncSession, project_id: UUID, bin_id: str, media_id: str
    ) -> Dict[str, str]:
        bin_uuid = _parse_uuid(bin_id, "bin_id")
        asset_uuid = _parse_uuid(media_id, "media_id")

        target_bin = (
            await db.execute(
                select(MediaBin).where(
                    MediaBin.id == bin_uuid, MediaBin.project_id == project_id
                )
            )
        ).scalar_one_or_none()
        if not target_bin:
            raise HTTPException(status_code=404, detail="Bin not found")

        asset = (
            await db.execute(
                select(MediaAsset).where(
                    MediaAsset.id == asset_uuid, MediaAsset.project_id == project_id
                )
            )
        ).scalar_one_or_none()
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found in project")

        existing = (
            await db.execute(
                select(MediaBinAsset).where(
                    MediaBinAsset.bin_id == bin_uuid,
                    MediaBinAsset.asset_id == asset_uuid,
                )
            )
        ).scalar_one_or_none()
        if not existing:
            db.add(MediaBinAsset(bin_id=bin_uuid, asset_id=asset_uuid))
            await db.commit()

        return {"bin_id": str(bin_uuid), "media_id": str(asset_uuid), "status": "linked"}

    async def remove_asset_from_bin(
        self, db: AsyncSession, project_id: UUID, bin_id: str, media_id: str
    ) -> None:
        bin_uuid = _parse_uuid(bin_id, "bin_id")
        asset_uuid = _parse_uuid(media_id, "media_id")
        target_bin = (
            await db.execute(
                select(MediaBin).where(
                    MediaBin.id == bin_uuid, MediaBin.project_id == project_id
                )
            )
        ).scalar_one_or_none()
        if not target_bin:
            raise HTTPException(status_code=404, detail="Bin not found")

        await db.execute(
            delete(MediaBinAsset).where(
                MediaBinAsset.bin_id == bin_uuid,
                MediaBinAsset.asset_id == asset_uuid,
            )
        )
        await db.commit()

    async def list_tags(self, db: AsyncSession, asset_id: UUID) -> List[str]:
        rows = (
            await db.execute(
                select(MediaTag.name)
                .join(MediaAssetTag, MediaTag.id == MediaAssetTag.tag_id)
                .where(MediaAssetTag.asset_id == asset_id)
                .order_by(MediaTag.name.asc())
            )
        ).scalars().all()
        return list(rows)

    async def add_tag(
        self, db: AsyncSession, asset_id: UUID, name: str
    ) -> List[str]:
        clean = name.strip().lower()
        if not clean:
            raise HTTPException(status_code=400, detail="Tag name cannot be empty")

        tag = (
            await db.execute(select(MediaTag).where(MediaTag.name == clean))
        ).scalar_one_or_none()
        if not tag:
            tag = MediaTag(name=clean)
            db.add(tag)
            await db.flush()

        link = (
            await db.execute(
                select(MediaAssetTag).where(
                    MediaAssetTag.asset_id == asset_id,
                    MediaAssetTag.tag_id == tag.id,
                )
            )
        ).scalar_one_or_none()
        if not link:
            db.add(MediaAssetTag(asset_id=asset_id, tag_id=tag.id))
        await db.commit()
        return await self.list_tags(db, asset_id)

    async def remove_tag(
        self, db: AsyncSession, asset_id: UUID, tag_name: str
    ) -> List[str]:
        clean = tag_name.strip().lower()
        tag = (
            await db.execute(select(MediaTag).where(MediaTag.name == clean))
        ).scalar_one_or_none()
        if tag:
            await db.execute(
                delete(MediaAssetTag).where(
                    MediaAssetTag.asset_id == asset_id,
                    MediaAssetTag.tag_id == tag.id,
                )
            )
            await db.commit()
        return await self.list_tags(db, asset_id)

    async def list_markers(
        self, db: AsyncSession, asset_id: UUID
    ) -> List[Dict[str, Any]]:
        markers = (
            await db.execute(
                select(MediaMarker)
                .where(MediaMarker.asset_id == asset_id)
                .order_by(MediaMarker.timestamp.asc())
            )
        ).scalars().all()
        return [
            {
                "id": str(m.id),
                "asset_id": str(m.asset_id),
                "timestamp": m.timestamp,
                "name": m.name,
                "color": m.color,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in markers
        ]

    async def add_marker(
        self,
        db: AsyncSession,
        asset_id: UUID,
        timestamp: float,
        name: str,
        color: Optional[str] = None,
    ) -> Dict[str, Any]:
        if timestamp < 0:
            raise HTTPException(status_code=400, detail="Timestamp must be >= 0")
        clean_name = name.strip() or "Marker"
        marker = MediaMarker(
            asset_id=asset_id,
            timestamp=float(timestamp),
            name=clean_name,
            color=color,
        )
        db.add(marker)
        await db.commit()
        await db.refresh(marker)
        return {
            "id": str(marker.id),
            "asset_id": str(marker.asset_id),
            "timestamp": marker.timestamp,
            "name": marker.name,
            "color": marker.color,
            "created_at": marker.created_at.isoformat() if marker.created_at else None,
        }

    async def delete_marker(
        self, db: AsyncSession, asset_id: UUID, marker_id: str
    ) -> None:
        marker_uuid = _parse_uuid(marker_id, "marker_id")
        marker = (
            await db.execute(
                select(MediaMarker).where(
                    MediaMarker.id == marker_uuid,
                    MediaMarker.asset_id == asset_id,
                )
            )
        ).scalar_one_or_none()
        if not marker:
            raise HTTPException(status_code=404, detail="Marker not found")
        await db.delete(marker)
        await db.commit()
