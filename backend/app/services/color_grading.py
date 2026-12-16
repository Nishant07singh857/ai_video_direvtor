"""
Color Grading Service — Phase 12
Provides LUT preset library, preset application, and AI-driven preset suggestions.

Canonical storage (Gap 1): a timeline preset is stored in
timeline_json["color_settings"] — the global grade the FFmpeg compiler
applies — and per-clip settings in clip["properties"]["color_grading"].
Legacy timeline_json["color_meta"] / ["clips_color"] are migrated into those
locations on write and lifted on read by core.timeline.normalize_timeline.
No schema migration is required for the existing Timeline model.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Timeline

# ---------------------------------------------------------------------------
# Built-in LUT preset definitions
# ---------------------------------------------------------------------------

BUILTIN_LUTS: Dict[str, Dict[str, Any]] = {
    "cinematic_warm": {
        "brightness": 0.05,
        "contrast": 1.1,
        "saturation": 0.9,
        "temperature": "warm",
        "description": "Warm cinematic look with lifted shadows",
        "icon": "🎬",
    },
    "documentary": {
        "brightness": 0.0,
        "contrast": 1.05,
        "saturation": 0.8,
        "temperature": "neutral",
        "description": "Desaturated, neutral tones for a documentary feel",
        "icon": "🎙️",
    },
    "vibrant": {
        "brightness": 0.0,
        "contrast": 1.0,
        "saturation": 1.4,
        "temperature": "neutral",
        "description": "Punchy, saturated colours for social content",
        "icon": "✨",
    },
    "bleach_bypass": {
        "brightness": -0.05,
        "contrast": 1.3,
        "saturation": 0.3,
        "temperature": "cold",
        "description": "High-contrast desaturated look (bleach bypass technique)",
        "icon": "🖤",
    },
    "golden_hour": {
        "brightness": 0.08,
        "contrast": 1.05,
        "saturation": 1.1,
        "temperature": "warm",
        "description": "Warm golden sunset tones",
        "icon": "🌅",
    },
}

# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def list_presets() -> list[Dict[str, Any]]:
    """Return all built-in LUT presets with their metadata."""
    return [
        {"name": name, **values}
        for name, values in BUILTIN_LUTS.items()
    ]


async def apply_color_preset(
    timeline_id: str,
    preset_name: str,
    db: AsyncSession,
) -> Dict[str, Any]:
    """
    Apply a named LUT preset to a Timeline.

    Color settings are persisted in timeline_json["color_settings"]
    (canonical; legacy "color_meta" is migrated and removed). The response
    keeps a "color_meta" alias of the same dict for API compatibility.
    Returns a dict summarising the updated timeline.

    Raises:
        ValueError: if the preset or timeline is not found.
    """
    if preset_name not in BUILTIN_LUTS:
        raise ValueError(
            f"Unknown preset '{preset_name}'. Available: {list(BUILTIN_LUTS)}"
        )

    result = await db.execute(
        select(Timeline).where(Timeline.id == UUID(str(timeline_id)))
    )
    timeline: Optional[Timeline] = result.scalar_one_or_none()
    if not timeline:
        raise ValueError(f"Timeline {timeline_id} not found")

    # Merge preset into canonical timeline_json["color_settings"]
    preset_values = {
        k: v
        for k, v in BUILTIN_LUTS[preset_name].items()
        if k not in ("description", "icon")
    }
    timeline_json: Dict[str, Any] = copy.deepcopy(dict(timeline.timeline_json or {}))
    existing_meta: Dict[str, Any] = dict(timeline_json.pop("color_meta", None) or {})
    existing_meta.update(dict(timeline_json.get("color_settings") or {}))
    existing_meta.update(preset_values)
    existing_meta["active_preset"] = preset_name
    timeline_json["color_settings"] = existing_meta

    timeline.timeline_json = timeline_json
    await db.commit()
    await db.refresh(timeline)

    return {
        "timeline_id": str(timeline.id),
        "preset_applied": preset_name,
        "color_settings": existing_meta,
        "color_meta": existing_meta,  # compat alias; canonical key above
    }


async def ai_suggest_color(shot_analysis: Dict[str, Any]) -> str:
    """
    Suggest the best LUT preset based on shot visual analysis data.

    Decision rules (evaluated in priority order):
    - ``brightness_score < 0.35`` → cinematic_warm  (dark shots)
    - ``motion_energy > 0.6``     → vibrant          (high-motion shots)
    - ``is_talking_head == True``  → documentary
    - ``temperature == 'warm'``    → golden_hour
    - ``temperature == 'cold'``    → bleach_bypass
    - default                     → documentary

    Args:
        shot_analysis: dict with keys such as brightness_score, motion_energy,
            is_talking_head, temperature (from the visual analyser).

    Returns:
        Preset name string.
    """
    brightness_score: float = float(shot_analysis.get("brightness_score", 0.5))
    motion_energy: float = float(shot_analysis.get("motion_energy", 0.0))
    is_talking_head: bool = bool(shot_analysis.get("is_talking_head", False))
    temperature: str = str(shot_analysis.get("temperature", "neutral")).lower()

    if brightness_score < 0.35:
        return "cinematic_warm"
    if motion_energy > 0.6:
        return "vibrant"
    if is_talking_head:
        return "documentary"
    if temperature == "warm":
        return "golden_hour"
    if temperature == "cold":
        return "bleach_bypass"
    return "documentary"


async def apply_clip_color_settings(
    timeline_id: str,
    clip_id: str,
    settings: Dict[str, Any],
    db: AsyncSession,
) -> Dict[str, Any]:
    """
    Apply per-clip colour settings into clip["properties"]["color_grading"]
    (canonical location the compiler reads). Legacy clips_color entries for
    the clip are migrated in and removed.

    Returns a summary dict. Raises ValueError if the clip is not on the
    timeline — settings are never stored where render cannot see them.
    """
    result = await db.execute(
        select(Timeline).where(Timeline.id == UUID(str(timeline_id)))
    )
    timeline: Optional[Timeline] = result.scalar_one_or_none()
    if not timeline:
        raise ValueError(f"Timeline {timeline_id} not found")

    timeline_json: Dict[str, Any] = copy.deepcopy(dict(timeline.timeline_json or {}))
    clips_color: Dict[str, Any] = dict(timeline_json.get("clips_color") or {})
    legacy = clips_color.pop(clip_id, None)
    if clips_color:
        timeline_json["clips_color"] = clips_color
    else:
        timeline_json.pop("clips_color", None)
    found = False
    for track in timeline_json.get("tracks", []):
        for clip in track.get("clips", []) if isinstance(track, dict) else []:
            if isinstance(clip, dict) and str(clip.get("id")) == str(clip_id):
                props = dict(clip.get("properties") or {}) if isinstance(clip.get("properties"), dict) else {}
                grading: Dict[str, Any] = {}
                if isinstance(legacy, dict):
                    grading.update(legacy)
                if isinstance(props.get("color_grading"), dict):
                    grading.update(props["color_grading"])
                grading.update(settings)
                props["color_grading"] = grading
                clip["properties"] = props
                found = True
    if not found:
        raise ValueError(f"Clip {clip_id} not found on timeline {timeline_id}")

    timeline.timeline_json = timeline_json
    await db.commit()
    await db.refresh(timeline)

    return {
        "timeline_id": str(timeline.id),
        "clip_id": clip_id,
        "color_settings": settings,
    }
