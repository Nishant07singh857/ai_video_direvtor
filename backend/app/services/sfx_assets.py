"""Synthesized SFX as real project media assets (labelled, reusable).

Rulebook SFX cues tabhi export me sunai denge jab wo asal audio clips
hon; export resolver har clip ko project media asset maangta hai.  Ye
helper numpy-synthesized WAV ko storage me likhta hai aur ek
``MediaAsset`` row banata/reuse karta hai — filename aur properties dono
me ``synth`` label rehta hai, library SFX ka jhootha claim nahi.
"""

from __future__ import annotations

import hashlib
import io
import uuid
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MediaAsset, MediaType
from app.models.media import MediaStatus
from app.services.editing_rulebook import SFX_DURATIONS, sfx_wav_bytes


async def ensure_synth_sfx_assets(
    db: AsyncSession, project_id: uuid.UUID, kinds: list[str],
) -> dict[str, Optional[MediaAsset]]:
    """Return {kind: asset|None}; None = storage fail (caller warns)."""
    from app.services.storage import get_storage_service

    out: dict[str, Optional[MediaAsset]] = {}
    storage = get_storage_service()
    for kind in sorted(set(kinds)):
        key = f"projects/{project_id}/sfx/synth-{kind}-v1.wav"
        existing = (await db.execute(select(MediaAsset).where(
            MediaAsset.storage_key == key))).scalar_one_or_none()
        if existing is not None:
            out[kind] = existing
            continue
        try:
            data = sfx_wav_bytes(kind)
            if not storage.exists(key):
                storage.save(key, io.BytesIO(data))
        except Exception:
            out[kind] = None
            continue
        asset = MediaAsset(
            id=uuid.uuid4(), project_id=project_id,
            original_filename=f"synth-sfx-{kind}.wav",
            storage_key=key, media_type=MediaType.AUDIO,
            mime_type="audio/wav", file_size=len(data),
            checksum=hashlib.sha256(data).hexdigest(),
            duration=SFX_DURATIONS[kind], audio_codec="pcm_s16le",
            status=MediaStatus.READY)
        db.add(asset)
        await db.flush()
        out[kind] = asset
    return out


def sfx_timeline_clips(cues: list[dict[str, Any]],
                       assets: dict[str, Optional[MediaAsset]],
                       *, start_order: int = 200) -> list[dict[str, Any]]:
    """Timeline audio clips for cues whose synthesized asset exists."""
    clips = []
    for i, cue in enumerate(cues):
        asset = assets.get(cue["kind"])
        if asset is None:
            continue
        dur = float(cue["duration"])
        clips.append({
            "id": str(uuid.uuid4()), "type": "audio",
            "source": {"media_asset_id": str(asset.id),
                       "storage_key": asset.storage_key},
            "source_start": 0.0, "source_end": dur,
            "source_duration": dur,
            "timeline_start": round(float(cue["start"]), 3),
            "timeline_duration": dur,
            "timeline_end": round(float(cue["start"]) + dur, 3),
            "sequence_order": start_order + i,
            "properties": {"role": "sfx", "volume": 0.7,
                           "sfx_kind": cue["kind"], "synthesized": True,
                           "source": "numpy_synth",
                           "peak_time": cue["peak_time"],
                           "why": cue["why"]},
        })
    return clips
