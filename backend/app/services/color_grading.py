"""
Color Grading Service — Phase 12
Provides LUT preset library, preset application, and AI-driven preset suggestions.

Color settings are stored inside timeline_json["color_meta"] so no schema migration
is required for the existing Timeline model.
"""

from __future__ import annotations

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

    Color settings are persisted inside timeline_json["color_meta"].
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

    # Merge preset into timeline_json["color_meta"]
    preset_values = {
        k: v
        for k, v in BUILTIN_LUTS[preset_name].items()
        if k not in ("description", "icon")
    }
    timeline_json: Dict[str, Any] = dict(timeline.timeline_json or {})
    existing_meta: Dict[str, Any] = dict(timeline_json.get("color_meta") or {})
    existing_meta.update(preset_values)
    existing_meta["active_preset"] = preset_name
    timeline_json["color_meta"] = existing_meta

    timeline.timeline_json = timeline_json
    await db.commit()
    await db.refresh(timeline)

    return {
        "timeline_id": str(timeline.id),
        "preset_applied": preset_name,
        "color_meta": existing_meta,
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
    Apply per-clip colour settings into timeline_json["clips_color"][clip_id].

    Returns a summary dict.
    """
    result = await db.execute(
        select(Timeline).where(Timeline.id == UUID(str(timeline_id)))
    )
    timeline: Optional[Timeline] = result.scalar_one_or_none()
    if not timeline:
        raise ValueError(f"Timeline {timeline_id} not found")

    timeline_json: Dict[str, Any] = dict(timeline.timeline_json or {})
    clips_color: Dict[str, Any] = dict(timeline_json.get("clips_color") or {})
    clips_color[clip_id] = settings
    timeline_json["clips_color"] = clips_color

    timeline.timeline_json = timeline_json
    await db.commit()
    await db.refresh(timeline)

    return {
        "timeline_id": str(timeline.id),
        "clip_id": clip_id,
        "color_settings": settings,
    }
