"""Built-in royalty-free synthesized music beds.

When the user asks the auto-editor for music but uploads no audio file,
the old behaviour was an honest refusal ("fake music nahi lagaya") and
the export shipped silent.  These beds close that gap without faking
anything: every bed is *generated tones* (chord pad + bass + simple
arpeggio/melody, synthesized with numpy into a WAV), labelled
"synthesized" in the filename, the timeline clip properties and the
editor's decision list.  No copyrighted material is involved, so the
beds are royalty-free by construction.  They are background beds, not
songs -- uploading a real track always takes precedence.

Beds are registered as real ``MediaAsset`` rows in the project because
the render compiler only resolves clips that reference project media
(``asset.storage_key`` must match); a bare storage_key clip would fail
export.  Generation is deterministic per (mood, duration) and the asset
is reused on re-runs (unique storage_key).
"""

from __future__ import annotations

import hashlib
import io
import math
import uuid
import wave
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.media import MediaAsset, MediaStatus, MediaType

# mood -> (bpm, chord progression as midi roots+quality, melody scale)
# Chords are (root_midi, intervals).  Progressions are bog-standard
# pop/film loops; the synthesis is ours.
_BEDS: dict[str, dict[str, Any]] = {
    "happy": {"bpm": 112, "title": "Khush Wala Bed (synthesized)",
              "chords": [(60, (0, 4, 7)), (55, (0, 4, 7)),
                         (57, (0, 3, 7)), (53, (0, 4, 7))]},
    "kids": {"bpm": 120, "title": "Baccho Wala Bed (synthesized)",
             "chords": [(60, (0, 4, 7)), (53, (0, 4, 7)),
                        (55, (0, 4, 7)), (60, (0, 4, 7))]},
    "emotional": {"bpm": 72, "title": "Bhavuk Bed (synthesized)",
                  "chords": [(57, (0, 3, 7)), (53, (0, 4, 7)),
                             (60, (0, 4, 7)), (55, (0, 4, 7))]},
    "cinematic": {"bpm": 80, "title": "Cinematic Bed (synthesized)",
                  "chords": [(50, (0, 3, 7)), (46, (0, 4, 7)),
                             (53, (0, 4, 7)), (48, (0, 4, 7))]},
    "motivational": {"bpm": 104, "title": "Jeet Wala Bed (synthesized)",
                     "chords": [(60, (0, 4, 7)), (55, (0, 4, 7)),
                                (53, (0, 4, 7)), (55, (0, 4, 7))]},
    "romantic": {"bpm": 76, "title": "Pyaar Wala Bed (synthesized)",
                 "chords": [(53, (0, 4, 7)), (48, (0, 4, 7)),
                            (50, (0, 3, 7)), (46, (0, 4, 7))]},
    "devotional": {"bpm": 66, "title": "Bhajan Drone Bed (synthesized)",
                   "chords": [(57, (0, 7, 12)), (57, (0, 7, 12)),
                              (55, (0, 7, 12)), (57, (0, 7, 12))]},
    "business": {"bpm": 100, "title": "Business Promo Bed (synthesized)",
                 "chords": [(60, (0, 4, 7)), (57, (0, 3, 7)),
                            (53, (0, 4, 7)), (55, (0, 4, 7))]},
    "travel": {"bpm": 108, "title": "Safar Wala Bed (synthesized)",
               "chords": [(62, (0, 4, 7)), (57, (0, 4, 7)),
                          (59, (0, 3, 7)), (55, (0, 4, 7))]},
}
DEFAULT_MOOD = "happy"
MAX_BED_SECONDS = 3600.0


def list_music_beds() -> list[dict[str, Any]]:
    """Catalog of built-in beds (all synthesized, royalty-free)."""
    return [
        {
            "mood": mood,
            "title": spec["title"],
            "bpm": spec["bpm"],
            "synthesized": True,
            "royalty_free": True,
            "note": "Generated tones (pad+bass+arpeggio), asal gaana nahi; "
                    "apna music upload karoge to wo lagega.",
        }
        for mood, spec in sorted(_BEDS.items())
    ]


def _freq(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def synthesize_music_bed_wav(mood: Optional[str], duration_seconds: float) -> bytes:
    """Render a deterministic synthesized bed as 16-bit mono WAV bytes.

    Sample rate drops for long beds so a 10-minute bed stays a sane file
    size (16 kHz mono = ~32 KB/s); short beds render at 44.1 kHz.
    """
    import numpy as np

    spec = _BEDS.get((mood or DEFAULT_MOOD).strip().lower(), _BEDS[DEFAULT_MOOD])
    duration = max(1.0, min(float(duration_seconds), MAX_BED_SECONDS))
    sample_rate = 44100 if duration <= 180 else 16000
    n = int(duration * sample_rate)
    t: Any = np.arange(n, dtype=np.float64) / sample_rate
    mix: Any = np.zeros(n, dtype=np.float64)

    beat = 60.0 / float(spec["bpm"])
    bar = beat * 4
    chords: list[tuple[int, tuple[int, ...]]] = spec["chords"]
    # Deterministic arpeggio pattern (chord-tone indices per eighth note).
    arp_pattern = (0, 1, 2, 1, 2, 1, 2, 1)
    n_bars = int(math.ceil(duration / bar))
    for bar_i in range(n_bars):
        root, intervals = chords[bar_i % len(chords)]
        start = int(bar_i * bar * sample_rate)
        end = min(n, int((bar_i + 1) * bar * sample_rate))
        if start >= end:
            break
        seg_t = t[start:end] - bar_i * bar
        seg: Any = np.zeros(end - start, dtype=np.float64)
        # Pad: soft chord tones with slow attack/release per bar.
        env = np.minimum(1.0, seg_t / (bar * 0.25)) * np.minimum(
            1.0, (bar - seg_t) / (bar * 0.25))
        for iv in intervals:
            f = _freq(root + iv)
            seg += 0.10 * np.sin(2 * np.pi * f * seg_t) * env
            seg += 0.03 * np.sin(2 * np.pi * f * 2 * seg_t) * env
        # Bass: root an octave down, gentle pulse on beats 1 and 3.
        bass_f = _freq(root - 12)
        pulse = 0.6 + 0.4 * np.cos(2 * np.pi * seg_t / (beat * 2))
        seg += 0.14 * np.sin(2 * np.pi * bass_f * seg_t) * pulse * env
        # Arpeggio melody: eighth notes, decaying pluck envelope.
        eighth = beat / 2
        for step, tone_idx in enumerate(arp_pattern):
            s0 = int(step * eighth * sample_rate)
            s1 = min(len(seg), int((step + 1) * eighth * sample_rate))
            if s0 >= s1:
                continue
            note = root + 12 + intervals[tone_idx % len(intervals)]
            nt = np.arange(s1 - s0, dtype=np.float64) / sample_rate
            pluck = np.exp(-nt * 6.0)
            seg[s0:s1] = seg[s0:s1] + 0.12 * np.sin(
                2 * np.pi * _freq(note) * nt) * pluck
        mix[start:end] += seg

    # Overall fade in/out + peak normalize to a bed-friendly level.
    fade = min(int(0.5 * sample_rate), n // 2)
    if fade > 0:
        ramp: Any = np.linspace(0.0, 1.0, fade)
        mix[:fade] *= ramp
        mix[-fade:] *= ramp[::-1]
    peak = float(np.max(np.abs(mix))) or 1.0
    mix = mix / peak * 0.55
    pcm = (np.clip(mix, -1.0, 1.0) * 32767).astype("<i2")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return buf.getvalue()


async def ensure_music_bed_asset(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    mood: Optional[str],
    duration_seconds: float,
) -> MediaAsset:
    """Get-or-create the synthesized bed as a project MediaAsset.

    Raises RuntimeError when beds are disabled by config; the caller
    turns that into honest guidance instead of silent output.
    """
    if not settings.MUSIC_BED_ENABLED:
        raise RuntimeError(
            "Built-in synthesized music beds are disabled "
            "(MUSIC_BED_ENABLED=false); upload a music file instead"
        )
    mood_key = (mood or DEFAULT_MOOD).strip().lower()
    if mood_key not in _BEDS:
        mood_key = DEFAULT_MOOD
    duration = round(max(1.0, min(float(duration_seconds), MAX_BED_SECONDS)), 3)
    storage_key = (
        f"synthesized-music/{project_id}/{mood_key}-{int(math.ceil(duration))}s.wav"
    )
    existing = (
        await db.execute(
            select(MediaAsset).where(MediaAsset.storage_key == storage_key)
        )
    ).scalar_one_or_none()
    if existing is not None and existing.project_id == project_id:
        return existing

    wav_bytes = synthesize_music_bed_wav(mood_key, duration)
    from app.services.storage import get_storage_service

    get_storage_service().save(storage_key, io.BytesIO(wav_bytes))
    asset = MediaAsset(
        id=uuid.uuid4(),
        project_id=project_id,
        original_filename=f"synthesized-music-bed-{mood_key}.wav",
        storage_key=storage_key,
        media_type=MediaType.AUDIO,
        mime_type="audio/wav",
        file_size=len(wav_bytes),
        checksum=hashlib.sha256(wav_bytes).hexdigest(),
        duration=duration,
        audio_codec="pcm_s16le",
        status=MediaStatus.READY,
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset
