import asyncio
import logging
import math
import uuid
from datetime import datetime, UTC
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.timeline import normalize_timeline
from app.models.media import MediaAsset
from app.models.multicam import MulticamSequence, MulticamAngle, SyncMethod
from app.models.phase4 import Timeline
from app.services.storage import get_storage_service

logger = logging.getLogger(__name__)


async def _extract_mono_pcm(file_path: str, sample_rate: int = 8000, max_seconds: int = 120) -> Optional[np.ndarray]:
    """Decode audio stream to float32 mono PCM array via FFmpeg for FFT cross-correlation."""
    cmd = [
        settings.FFMPEG_PATH or "ffmpeg",
        "-v", "error",
        "-t", str(max_seconds),
        "-i", file_path,
        "-vn",
        "-ac", "1",
        "-ar", str(sample_rate),
        "-f", "f32le",
        "pipe:1",
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    if proc.returncode != 0 or not stdout:
        return None
    samples = np.frombuffer(stdout, dtype=np.float32)
    if samples.size < sample_rate // 10:
        return None
    return samples


def _fft_lag_seconds(ref: np.ndarray, target: np.ndarray, sample_rate: int = 8000, max_lag_sec: float = 30.0) -> float:
    """Estimate lag (seconds) by which `target` leads/lags `ref` via normalized FFT cross-correlation."""
    ref_z = ref - float(np.mean(ref))
    tgt_z = target - float(np.mean(target))
    ref_std = float(np.std(ref_z))
    tgt_std = float(np.std(tgt_z))
    if ref_std < 1e-6 or tgt_std < 1e-6:
        return 0.0

    n = ref_z.size + tgt_z.size - 1
    n_fft = 1 << (n - 1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(tgt_z, n_fft) * np.conj(np.fft.rfft(ref_z, n_fft)), n_fft)

    max_shift = min(int(max_lag_sec * sample_rate), ref_z.size - 1, tgt_z.size - 1)
    if max_shift <= 0:
        return 0.0

    # Zero lag sits at index 0; negative lags sit at end of circular buffer
    pos_corr = corr[:max_shift + 1]
    neg_corr = corr[-max_shift:]
    best_pos_idx = int(np.argmax(pos_corr))
    best_neg_idx = int(np.argmax(neg_corr))

    if float(pos_corr[best_pos_idx]) >= float(neg_corr[best_neg_idx]):
        lag_samples = best_pos_idx
    else:
        lag_samples = -(max_shift - best_neg_idx)
    return round(lag_samples / float(sample_rate), 3)


class MulticamService:
    def __init__(self):
        pass

    def get_info(self) -> Dict[str, str]:
        return {"status": "ok", "module": "multicam"}

    async def _analyze_audio_sync_offsets(
        self, angles: List[Dict[str, Any]], db: AsyncSession
    ) -> List[float]:
        """
        Compute real audio sync offsets (seconds relative to Angle 0) via FFmpeg PCM + FFT cross-correlation.
        Explicit non-zero offsets on inputs are preserved; assets without local audio return 0.0.
        """
        offsets: List[float] = []
        if not angles:
            return offsets

        storage = get_storage_service()
        storage_root = Path(getattr(storage, "root", None) or settings.MEDIA_STORAGE_ROOT).resolve()

        async def _resolve_angle_audio(angle_data: Dict[str, Any]) -> Optional[np.ndarray]:
            media_id = angle_data.get("media_id") or angle_data.get("media_asset_id")
            if not media_id:
                return None
            try:
                media_uuid = uuid.UUID(str(media_id))
            except ValueError:
                return None
            asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == media_uuid))).scalar_one_or_none()
            if not asset or not asset.storage_key:
                return None
            path = Path(storage.get_path(asset.storage_key)).resolve()
            try:
                path.relative_to(storage_root)
            except ValueError:
                return None
            if not path.is_file():
                return None
            return await _extract_mono_pcm(str(path))

        ref_pcm: Optional[np.ndarray] = None
        for idx, angle_data in enumerate(angles):
            explicit_offset = float(angle_data.get("sync_offset", angle_data.get("offset_seconds", 0.0)) or 0.0)
            if idx == 0:
                ref_pcm = await _resolve_angle_audio(angle_data)
                offsets.append(0.0)
                continue

            if explicit_offset != 0.0:
                offsets.append(round(explicit_offset, 3))
                continue

            if ref_pcm is not None:
                tgt_pcm = await _resolve_angle_audio(angle_data)
                if tgt_pcm is not None:
                    offsets.append(_fft_lag_seconds(ref_pcm, tgt_pcm))
                    continue

            offsets.append(0.0)

        return offsets

    async def create_multicam_sequence(
        self,
        project_id: Union[str, uuid.UUID],
        name: str,
        angles: List[Dict[str, Any]],
        sync_method: str = "manual",
        db: Optional[AsyncSession] = None,
    ) -> MulticamSequence:
        """
        Creates a MulticamSequence in the DB with associated MulticamAngle entries.
        Supports sync methods: 'audio_sync', 'timecode', 'manual'.
        """
        if db is None:
            raise ValueError("Database session is required.")

        proj_uuid = uuid.UUID(str(project_id))

        # Map sync_method string to SyncMethod enum
        method_str = (sync_method or "manual").lower().strip()
        if method_str in ("audio", "audio_sync"):
            enum_sync = SyncMethod.AUDIO_SYNC
        elif method_str == "timecode":
            enum_sync = SyncMethod.TIMECODE
        elif method_str == "marker":
            enum_sync = SyncMethod.MARKER
        elif method_str == "in_point":
            enum_sync = SyncMethod.IN_POINT
        elif method_str == "out_point":
            enum_sync = SyncMethod.OUT_POINT
        else:
            enum_sync = SyncMethod.MANUAL

        # Compute offsets if audio_sync
        audio_offsets = []
        if enum_sync == SyncMethod.AUDIO_SYNC:
            audio_offsets = await self._analyze_audio_sync_offsets(angles, db)

        sequence_id = uuid.uuid4()
        sequence = MulticamSequence(
            id=sequence_id,
            project_id=proj_uuid,
            name=name,
            sync_method=enum_sync,
            cuts=[],
        )
        db.add(sequence)
        await db.flush()

        angle_models: List[MulticamAngle] = []
        for idx, angle_data in enumerate(angles):
            media_id = angle_data.get("media_id") or angle_data.get("media_asset_id")
            if not media_id:
                continue
            media_uuid = uuid.UUID(str(media_id))
            label = angle_data.get("label") or angle_data.get("name") or f"Camera {chr(65 + idx)}"
            cam_name = angle_data.get("camera_name") or label

            if enum_sync == SyncMethod.AUDIO_SYNC and idx < len(audio_offsets):
                offset_sec = audio_offsets[idx]
            else:
                offset_sec = float(angle_data.get("sync_offset", angle_data.get("offset_seconds", 0.0)) or 0.0)

            angle = MulticamAngle(
                id=uuid.uuid4(),
                sequence_id=sequence_id,
                media_asset_id=media_uuid,
                name=label,
                camera_name=cam_name,
                offset_seconds=offset_sec,
            )
            db.add(angle)
            angle_models.append(angle)

        await db.flush()

        # Set default active angle and audio source angle
        if angle_models:
            sequence.active_angle_id = angle_models[0].id
            sequence.audio_source_angle_id = angle_models[0].id
            # Initial cut at 0.0s with first camera
            sequence.cuts = [{
                "angle_id": str(angle_models[0].id),
                "at_time": 0.0,
                "timestamp": 0.0,
            }]

        await db.commit()

        # Reload with angles relation
        res = await db.execute(
            select(MulticamSequence)
            .options(selectinload(MulticamSequence.angles))
            .where(MulticamSequence.id == sequence_id)
        )
        loaded = res.scalar_one()
        return loaded

    async def cut_to_angle(
        self,
        sequence_id: Union[str, uuid.UUID],
        angle_id: Union[str, uuid.UUID],
        at_time: float,
        db: AsyncSession,
    ) -> List[Dict[str, Any]]:
        """
        Inserts a cut point in the multicam sequence at `at_time` and
        switches the active camera to `angle_id` from that point.
        Returns the updated sequence cut list.
        """
        seq_uuid = uuid.UUID(str(sequence_id))
        ang_uuid = uuid.UUID(str(angle_id))
        at_time_float = max(0.0, round(float(at_time), 3))

        res = await db.execute(
            select(MulticamSequence)
            .options(selectinload(MulticamSequence.angles))
            .where(MulticamSequence.id == seq_uuid)
        )
        sequence = res.scalar_one_or_none()
        if not sequence:
            raise ValueError(f"MulticamSequence with ID {sequence_id} not found.")

        # Verify angle exists in sequence
        angle_found = any(a.id == ang_uuid for a in sequence.angles)
        if not angle_found:
            raise ValueError(f"Angle {angle_id} does not belong to sequence {sequence_id}.")

        cuts = list(sequence.cuts or [])

        # Check if cut at exact timestamp exists
        updated = False
        for c in cuts:
            if math.isclose(float(c.get("at_time", c.get("timestamp", 0.0))), at_time_float, abs_tol=0.02):
                c["angle_id"] = str(ang_uuid)
                c["at_time"] = at_time_float
                c["timestamp"] = at_time_float
                updated = True
                break

        if not updated:
            cuts.append({
                "angle_id": str(ang_uuid),
                "at_time": at_time_float,
                "timestamp": at_time_float,
            })

        # Sort cuts chronologically
        cuts.sort(key=lambda x: float(x.get("at_time", x.get("timestamp", 0.0))))

        sequence.cuts = cuts
        sequence.active_angle_id = ang_uuid
        sequence.updated_at = datetime.now(UTC)

        await db.commit()
        return sequence.cuts

    async def flatten_multicam(
        self,
        sequence_id: Union[str, uuid.UUID],
        timeline_id: Optional[Union[str, uuid.UUID]],
        db: AsyncSession,
    ) -> Dict[str, Any]:
        """
        Takes all cut decisions and produces a flat timeline with clips from each angle.
        Updates DB timeline if timeline_id is provided, and returns modified timeline JSON.
        """
        seq_uuid = uuid.UUID(str(sequence_id))
        res = await db.execute(
            select(MulticamSequence)
            .options(
                selectinload(MulticamSequence.angles).selectinload(MulticamAngle.media_asset)
            )
            .where(MulticamSequence.id == seq_uuid)
        )
        sequence = res.scalar_one_or_none()
        if not sequence:
            raise ValueError(f"MulticamSequence with ID {sequence_id} not found.")

        if not sequence.angles:
            raise ValueError(f"MulticamSequence {sequence_id} has no angles.")

        angle_map = {str(a.id): a for a in sequence.angles}
        default_angle = sequence.active_angle or sequence.angles[0]

        cuts = list(sequence.cuts or [])
        if not cuts:
            cuts = [{
                "angle_id": str(default_angle.id),
                "at_time": 0.0,
                "timestamp": 0.0,
            }]

        cuts.sort(key=lambda x: float(x.get("at_time", x.get("timestamp", 0.0))))
        if cuts[0].get("at_time", 0.0) > 0.0:
            cuts.insert(0, {
                "angle_id": str(default_angle.id),
                "at_time": 0.0,
                "timestamp": 0.0,
            })

        # Determine total duration across media assets
        max_duration = 0.0
        for angle in sequence.angles:
            asset = angle.media_asset
            if asset and asset.duration:
                asset_dur = max(0.0, float(asset.duration) - float(angle.offset_seconds or 0.0))
                max_duration = max(max_duration, asset_dur)

        last_cut_time = cuts[-1].get("at_time", cuts[-1].get("timestamp", 0.0))
        if max_duration <= last_cut_time:
            max_duration = last_cut_time + 10.0

        if max_duration <= 0.0:
            max_duration = 60.0

        flat_clips: List[Dict[str, Any]] = []
        for i in range(len(cuts)):
            current_cut = cuts[i]
            current_angle_id = str(current_cut.get("angle_id"))
            angle = angle_map.get(current_angle_id, default_angle)

            seg_start = float(current_cut.get("at_time", current_cut.get("timestamp", 0.0)))
            if i + 1 < len(cuts):
                seg_end = float(cuts[i + 1].get("at_time", cuts[i + 1].get("timestamp", 0.0)))
            else:
                seg_end = max_duration

            seg_duration = round(max(0.0, seg_end - seg_start), 3)
            if seg_duration <= 0.0:
                continue

            offset = float(angle.offset_seconds or 0.0)
            source_start = round(max(0.0, seg_start + offset), 3)
            source_end = round(source_start + seg_duration, 3)

            asset = angle.media_asset
            storage_key = ""
            if asset:
                storage_key = asset.storage_path or asset.file_path or f"media/{asset.id}.mp4"

            flat_clips.append({
                "id": f"clip-multicam-{i+1}-{uuid.uuid4().hex[:6]}",
                "type": "video",
                "media_asset_id": str(angle.media_asset_id),
                "source": {
                    "storage_key": storage_key,
                    "media_asset_id": str(angle.media_asset_id),
                },
                "timeline_start": round(seg_start, 3),
                "timeline_duration": seg_duration,
                "timeline_end": round(seg_end, 3),
                "source_start": source_start,
                "source_end": source_end,
                "properties": {
                    "multicam_sequence_id": str(sequence.id),
                    "angle_id": str(angle.id),
                    "angle_name": angle.name,
                    "camera_name": angle.camera_name,
                    "sync_offset": offset,
                },
            })

        raw_timeline = {
            "schema": "ai-video-director-timeline-v1",
            "version": 1,
            "tracks": [
                {
                    "id": "video-1",
                    "type": "video",
                    "track_index": 0,
                    "clips": flat_clips,
                }
            ],
            "total_duration": max_duration,
        }
        normalized = normalize_timeline(raw_timeline)

        # If a timeline_id was provided, update the Timeline model in the DB
        if timeline_id:
            try:
                tl_uuid = uuid.UUID(str(timeline_id))
                tl_res = await db.execute(select(Timeline).where(Timeline.id == tl_uuid))
                timeline_record = tl_res.scalar_one_or_none()
                if timeline_record:
                    timeline_record.timeline_json = normalized
                    timeline_record.total_duration = normalized.get("total_duration", max_duration)
                    timeline_record.updated_at = datetime.now(UTC)
                    await db.commit()
            except Exception as e:
                logger.warning(f"Failed to update Timeline record {timeline_id}: {e}")

        return normalized

    async def list_sequences(
        self,
        project_id: Union[str, uuid.UUID],
        db: AsyncSession,
    ) -> List[MulticamSequence]:
        """List all multicam sequences for a project."""
        proj_uuid = uuid.UUID(str(project_id))
        res = await db.execute(
            select(MulticamSequence)
            .options(
                selectinload(MulticamSequence.angles).selectinload(MulticamAngle.media_asset)
            )
            .where(MulticamSequence.project_id == proj_uuid)
            .order_by(MulticamSequence.created_at.desc())
        )
        return list(res.scalars().all())

    async def get_sequence(
        self,
        sequence_id: Union[str, uuid.UUID],
        db: AsyncSession,
    ) -> Optional[MulticamSequence]:
        """Fetch a single multicam sequence with its angles."""
        seq_uuid = uuid.UUID(str(sequence_id))
        res = await db.execute(
            select(MulticamSequence)
            .options(
                selectinload(MulticamSequence.angles).selectinload(MulticamAngle.media_asset)
            )
            .where(MulticamSequence.id == seq_uuid)
        )
        return res.scalar_one_or_none()


# Global singleton instance
multicam_service = MulticamService()
