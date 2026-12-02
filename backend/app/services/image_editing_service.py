"""Image Editing Service (Phase 15): Pillow transforms, filters, and Ken Burns persistence."""

from __future__ import annotations

import hashlib
import io
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import HTTPException
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.image_editing import ImageOnTimeline
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline
from app.models.project import Project
from app.models.user import User
from app.services.media_resolver import resolve_media_path
from app.services.storage import get_storage_service


PAN_VECTORS: Dict[str, tuple[float, float]] = {
    "none": (0.0, 0.0),
    "left": (-0.5, 0.0),
    "right": (0.5, 0.0),
    "up": (0.0, -0.5),
    "down": (0.0, 0.5),
    "top-left": (-0.5, -0.5),
    "top-right": (0.5, -0.5),
    "bottom-left": (-0.5, 0.5),
    "bottom-right": (0.5, 0.5),
}


def _parse_uuid(value: str, label: str = "UUID") -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid {label}") from exc


def _apply_preset(img: Image.Image, preset: Optional[str]) -> Image.Image:
    if not preset or preset == "none":
        return img
    key = preset.lower().strip()
    if key == "grayscale":
        return ImageOps.grayscale(img).convert("RGB")
    if key == "sepia":
        gray = ImageOps.grayscale(img)
        return ImageOps.colorize(gray, black="#2c1d0f", white="#f5e1c0").convert("RGB")
    if key == "vivid":
        img = ImageEnhance.Color(img).enhance(1.35)
        return ImageEnhance.Contrast(img).enhance(1.15)
    if key == "warm":
        r, g, b = img.split()[:3]
        r = r.point(lambda p: min(255, int(p * 1.08)))
        b = b.point(lambda p: int(p * 0.92))
        return Image.merge("RGB", (r, g, b))
    if key == "cool":
        r, g, b = img.split()[:3]
        r = r.point(lambda p: int(p * 0.92))
        b = b.point(lambda p: min(255, int(p * 1.08)))
        return Image.merge("RGB", (r, g, b))
    return img


class ImageEditingService:
    """Handles still-image edits via Pillow and Ken Burns keyframes on timelines."""

    def get_info(self) -> Dict[str, str]:
        return {"status": "ok", "module": "image_editing"}

    async def process_image(
        self,
        *,
        db: AsyncSession,
        current_user: User,
        media_id: Optional[str] = None,
        file_path: Optional[str] = None,
        brightness: float = 1.0,
        contrast: float = 1.0,
        saturation: float = 1.0,
        sharpness: float = 1.0,
        blur: float = 0.0,
        rotate: float = 0.0,
        flip_horizontal: bool = False,
        flip_vertical: bool = False,
        crop: Optional[Dict[str, float]] = None,
        resize: Optional[Dict[str, int]] = None,
        preset: Optional[str] = None,
        output_format: str = "PNG",
    ) -> Dict[str, Any]:
        resolved_path = await resolve_media_path(
            db=db,
            current_user=current_user,
            media_id=media_id,
            file_path=file_path,
        )

        source_asset: Optional[MediaAsset] = None
        if media_id:
            source_uuid = _parse_uuid(media_id, "media_id")
            source_asset = (
                await db.execute(
                    select(MediaAsset)
                    .join(Project, Project.id == MediaAsset.project_id)
                    .where(MediaAsset.id == source_uuid, Project.user_id == current_user.id)
                )
            ).scalar_one_or_none()

        try:
            with Image.open(resolved_path) as raw_img:
                has_alpha = raw_img.mode in ("RGBA", "LA")
                img = raw_img.convert("RGB")

                if crop:
                    w_px, h_px = img.size
                    x0 = max(0, min(w_px - 1, int(crop.get("x", 0.0) * w_px)))
                    y0 = max(0, min(h_px - 1, int(crop.get("y", 0.0) * h_px)))
                    cw = max(1, int(crop.get("w", 1.0) * w_px))
                    ch = max(1, int(crop.get("h", 1.0) * h_px))
                    x1 = min(w_px, x0 + cw)
                    y1 = min(h_px, y0 + ch)
                    if x1 > x0 and y1 > y0:
                        img = img.crop((x0, y0, x1, y1))

                if resize and resize.get("width") and resize.get("height"):
                    rw = max(16, min(4096, int(resize["width"])))
                    rh = max(16, min(4096, int(resize["height"])))
                    img = img.resize((rw, rh), Image.Resampling.LANCZOS)

                if rotate:
                    img = img.rotate(-float(rotate), expand=True, fillcolor=(0, 0, 0))
                if flip_horizontal:
                    img = ImageOps.mirror(img)
                if flip_vertical:
                    img = ImageOps.flip(img)

                if abs(brightness - 1.0) > 1e-3:
                    img = ImageEnhance.Brightness(img).enhance(brightness)
                if abs(contrast - 1.0) > 1e-3:
                    img = ImageEnhance.Contrast(img).enhance(contrast)
                if abs(saturation - 1.0) > 1e-3:
                    img = ImageEnhance.Color(img).enhance(saturation)
                if abs(sharpness - 1.0) > 1e-3:
                    img = ImageEnhance.Sharpness(img).enhance(sharpness)
                if blur > 0:
                    img = img.filter(ImageFilter.GaussianBlur(radius=min(25.0, float(blur))))

                img = _apply_preset(img, preset)

                fmt = "JPEG" if output_format.upper() in ("JPG", "JPEG") else "PNG"
                ext = ".jpg" if fmt == "JPEG" else ".png"
                mime = "image/jpeg" if fmt == "JPEG" else "image/png"

                buf = io.BytesIO()
                img.save(buf, format=fmt)
                data = buf.getvalue()
                out_w, out_h = img.size
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=400, detail=f"Image processing failed: {exc}"
            ) from exc

        storage = get_storage_service()
        new_id = uuid.uuid4()
        proj_prefix = str(source_asset.project_id) if source_asset else str(current_user.id)
        storage_key = f"projects/{proj_prefix}/images/{new_id}{ext}"
        storage.save(storage_key, io.BytesIO(data))

        derived_asset_id: Optional[str] = None
        if source_asset:
            stem = Path(source_asset.original_filename).stem
            derived = MediaAsset(
                id=new_id,
                project_id=source_asset.project_id,
                original_filename=f"{stem}_edited{ext}",
                storage_key=storage_key,
                media_type=MediaType.IMAGE,
                mime_type=mime,
                file_size=len(data),
                checksum=hashlib.sha256(data).hexdigest(),
                width=out_w,
                height=out_h,
                status=MediaStatus.READY,
            )
            db.add(derived)
            await db.commit()
            await db.refresh(derived)
            derived_asset_id = str(derived.id)

        return {
            "status": "ok",
            "media_id": derived_asset_id,
            "source_media_id": str(source_asset.id) if source_asset else None,
            "storage_key": storage_key,
            "width": out_w,
            "height": out_h,
            "file_size": len(data),
            "preserved_alpha": has_alpha and fmt == "PNG",
        }

    async def upsert_ken_burns(
        self,
        *,
        db: AsyncSession,
        current_user: User,
        timeline_id: str,
        media_asset_id: str,
        track_item_id: str,
        start_time: float = 0.0,
        duration: float = 5.0,
        start_zoom: float = 100.0,
        end_zoom: float = 120.0,
        pan_direction: str = "none",
    ) -> Dict[str, Any]:
        tl_uuid = _parse_uuid(timeline_id, "timeline_id")
        media_uuid = _parse_uuid(media_asset_id, "media_asset_id")

        timeline = (
            await db.execute(
                select(Timeline)
                .join(Project, Project.id == Timeline.project_id)
                .where(Timeline.id == tl_uuid, Project.user_id == current_user.id)
            )
        ).scalar_one_or_none()
        if not timeline:
            raise HTTPException(status_code=404, detail="Timeline not found")

        asset = (
            await db.execute(
                select(MediaAsset).where(
                    MediaAsset.id == media_uuid,
                    MediaAsset.project_id == timeline.project_id,
                )
            )
        ).scalar_one_or_none()
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found in project")

        # UI passes zoom as percentage (100 = 1.0x) or scale factor (<= 5.0).
        z_start = float(start_zoom) / 100.0 if start_zoom > 5.0 else float(start_zoom)
        z_end = float(end_zoom) / 100.0 if end_zoom > 5.0 else float(end_zoom)
        z_start = max(0.25, min(4.0, z_start))
        z_end = max(0.25, min(4.0, z_end))

        px, py = PAN_VECTORS.get(pan_direction, (0.0, 0.0))
        start_w = min(1.0, round(1.0 / max(1.0, z_start), 4))
        end_w = min(1.0, round(1.0 / max(1.0, z_end), 4))
        start_crop = {"x": round((1.0 - start_w) / 2.0, 4), "y": round((1.0 - start_w) / 2.0, 4), "w": start_w, "h": start_w}
        end_crop = {
            "x": round(max(0.0, min(1.0 - end_w, (1.0 - end_w) / 2.0 + px * 0.25)), 4),
            "y": round(max(0.0, min(1.0 - end_w, (1.0 - end_w) / 2.0 + py * 0.25)), 4),
            "w": end_w,
            "h": end_w,
        }

        existing = (
            await db.execute(
                select(ImageOnTimeline).where(
                    ImageOnTimeline.timeline_id == tl_uuid,
                    ImageOnTimeline.track_item_id == track_item_id,
                )
            )
        ).scalar_one_or_none()

        if existing:
            existing.media_asset_id = media_uuid
            existing.start_time = float(start_time)
            existing.duration = float(duration)
            existing.start_crop = start_crop
            existing.end_crop = end_crop
            existing.pan_x = px
            existing.pan_y = py
            existing.zoom_start = z_start
            existing.zoom_end = z_end
            record = existing
        else:
            record = ImageOnTimeline(
                timeline_id=tl_uuid,
                media_asset_id=media_uuid,
                track_item_id=track_item_id,
                start_time=float(start_time),
                duration=float(duration),
                start_crop=start_crop,
                end_crop=end_crop,
                pan_x=px,
                pan_y=py,
                zoom_start=z_start,
                zoom_end=z_end,
            )
            db.add(record)

        await db.commit()
        await db.refresh(record)
        return self._serialize_ken_burns(record)

    async def list_ken_burns(
        self, db: AsyncSession, current_user: User, timeline_id: str
    ) -> List[Dict[str, Any]]:
        tl_uuid = _parse_uuid(timeline_id, "timeline_id")
        timeline = (
            await db.execute(
                select(Timeline)
                .join(Project, Project.id == Timeline.project_id)
                .where(Timeline.id == tl_uuid, Project.user_id == current_user.id)
            )
        ).scalar_one_or_none()
        if not timeline:
            raise HTTPException(status_code=404, detail="Timeline not found")

        rows = (
            await db.execute(
                select(ImageOnTimeline)
                .where(ImageOnTimeline.timeline_id == tl_uuid)
                .order_by(ImageOnTimeline.start_time.asc())
            )
        ).scalars().all()
        return [self._serialize_ken_burns(r) for r in rows]

    async def delete_ken_burns(
        self, db: AsyncSession, current_user: User, entry_id: str
    ) -> None:
        entry_uuid = _parse_uuid(entry_id, "entry_id")
        entry = (
            await db.execute(
                select(ImageOnTimeline)
                .join(Timeline, Timeline.id == ImageOnTimeline.timeline_id)
                .join(Project, Project.id == Timeline.project_id)
                .where(ImageOnTimeline.id == entry_uuid, Project.user_id == current_user.id)
            )
        ).scalar_one_or_none()
        if not entry:
            raise HTTPException(status_code=404, detail="Ken Burns entry not found")
        await db.delete(entry)
        await db.commit()

    @staticmethod
    def _serialize_ken_burns(r: ImageOnTimeline) -> Dict[str, Any]:
        return {
            "id": str(r.id),
            "timeline_id": str(r.timeline_id),
            "media_asset_id": str(r.media_asset_id),
            "track_item_id": r.track_item_id,
            "start_time": r.start_time,
            "duration": r.duration,
            "start_crop": r.start_crop,
            "end_crop": r.end_crop,
            "pan_x": r.pan_x,
            "pan_y": r.pan_y,
            "zoom_start": r.zoom_start,
            "zoom_end": r.zoom_end,
        }
