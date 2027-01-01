"""Template-upload flow: extract a reusable template from a reference video,
match a project's own media (video or photos) into its slots, and generate a
renderer-ready timeline.

Grounding / honesty rules
-------------------------
* Slots come from real analysis rows (``VideoShot``) and real perception
  rows (``PerceptionEvent``).  Nothing is invented: a slot's
  ``target_theme`` is the dominant detected object label in that shot (or
  ``None`` when perception never ran), and ``text_placeholder`` is OCR text
  actually seen in the shot (or ``None``).
* ``beatmap`` is the list of shot-boundary timestamps.  That is *cut
  timing*, not music beats.  Real beat detection exists separately
  (``beat_detection`` service) and only runs on audio the user uploaded
  to their own project when they pass ``audio_asset_id`` +
  ``beat_sync=True``; no copyrighted/trending audio is ever fetched.
* Matching is a deterministic greedy assignment over an explicit score
  (label overlap, aspect fit, duration fit, media type).  Assets are never
  reused; when there are fewer usable assets than slots the unfilled slots
  are listed, not silently filled with duplicates.
* Generation emits the canonical timeline shape the FFmpeg compiler
  actually reads: base-track clips with ``properties.transition`` (xfade),
  still images with ``properties.ken_burns`` (zoompan), text as
  ``graphics_layers`` (drawtext), global colour as ``color_settings`` and
  per-clip ``properties.effects`` / ``properties.color_grading``.
"""

from __future__ import annotations

import math
import uuid
from collections import Counter
from math import gcd
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeline import TIMELINE_SCHEMA, normalize_timeline, validate_timeline
from app.models import MediaAsset, MediaType, Project, Timeline, TimelineStatus, User
from app.models.analysis import VideoShot
from app.models.perception import PerceptionEvent
from app.models.template import VideoTemplate
from app.services import editing_rulebook as rb
from app.services.animation_service import (
    AnimationError, animated_transition, apply_animation,
    describe_animation, resolve_animation_config)
from app.services.background_service import (
    BackgroundError, apply_background, clean_background,
    describe_background, resolve_background)

BEAT_DETECTION_LIMIT = (
    "beatmap is shot-boundary (cut) timing from shot detection, not music "
    "beats: no audio onset/beat tracking exists in the analysis pipeline"
)

# Effect types the FFmpeg compiler's _EFFECT_MAP actually renders.
KNOWN_EFFECT_TYPES = {
    "BLUR", "SHARPEN", "VIGNETTE", "FILM_GRAIN", "GLOW", "SPEED_RAMP",
    "CHROMA_KEY", "STABILIZE", "BRIGHTNESS", "CONTRAST",
    "PARALLAX_3D", "PERSPECTIVE_TILT", "ORBIT_3D",
}
_COLOR_KEYS = ("brightness", "contrast", "saturation", "temperature")
_DEFAULT_TRANSITION = {"type": "fade", "duration": 0.5}


class TemplateFlowError(Exception):
    """Flow failure carrying an HTTP status and a JSON-able detail."""

    def __init__(self, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


# --------------------------------------------------------------------------
# Serialisation / ownership
# --------------------------------------------------------------------------

def serialize_template(template: VideoTemplate) -> dict[str, Any]:
    return {
        "id": str(template.id),
        "name": template.name,
        "description": template.description,
        "beatmap": template.beatmap,
        "media_slots": template.media_slots,
        "global_effects": template.global_effects,
        "is_public": bool(template.is_public),
        "created_by": str(template.created_by) if template.created_by else None,
        "project_id": str(template.project_id) if template.project_id else None,
        "audio_asset_id": str(template.audio_asset_id) if template.audio_asset_id else None,
        "created_at": template.created_at.isoformat() if template.created_at else None,
        "updated_at": template.updated_at.isoformat() if template.updated_at else None,
    }


async def get_visible_template(
    db: AsyncSession, template_id: uuid.UUID, user: User
) -> VideoTemplate:
    """Owner-or-public lookup.  Invisible templates 404 (no existence leak).

    Visible when public, created by the caller, or extracted from a project
    the caller owns.  Legacy templates with no owner are public-only.
    """
    template = (
        await db.execute(select(VideoTemplate).where(VideoTemplate.id == template_id))
    ).scalar_one_or_none()
    if template is None:
        raise TemplateFlowError(404, "Template not found")
    if template.is_public or template.created_by == user.id:
        return template
    if template.project_id is not None:
        owner = (
            await db.execute(
                select(Project.user_id).where(Project.id == template.project_id)
            )
        ).scalar_one_or_none()
        if owner == user.id:
            return template
    raise TemplateFlowError(404, "Template not found")


async def _get_owned_project(db: AsyncSession, project_id: uuid.UUID, user: User) -> Project:
    project = (
        await db.execute(
            select(Project).where(Project.id == project_id, Project.user_id == user.id)
        )
    ).scalar_one_or_none()
    if project is None:
        raise TemplateFlowError(404, "Project not found")
    return project


async def _get_project_assets(
    db: AsyncSession, project_id: uuid.UUID, asset_ids: list[uuid.UUID]
) -> dict[uuid.UUID, MediaAsset]:
    if not asset_ids:
        return {}
    rows = (
        await db.execute(
            select(MediaAsset).where(
                MediaAsset.project_id == project_id,
                MediaAsset.id.in_(asset_ids),
            )
        )
    ).scalars().all()
    return {a.id: a for a in rows}


def _slots_of(template: VideoTemplate) -> list[dict[str, Any]]:
    slots = [dict(s) for s in (template.media_slots or []) if isinstance(s, dict)]
    if not slots:
        raise TemplateFlowError(422, "Template has no media slots")
    seen: set[int] = set()
    for i, slot in enumerate(slots):
        slot.setdefault("slot_index", i)
        try:
            idx = int(slot["slot_index"])
        except (TypeError, ValueError):
            raise TemplateFlowError(
                422, f"Template slot_index {slot['slot_index']!r} is not an integer")
        if idx in seen:
            raise TemplateFlowError(422, f"Duplicate template slot_index {idx}")
        seen.add(idx)
        slot["slot_index"] = idx
        # Non-numeric duration used to 500, NaN slipped through (P2-10).
        try:
            dur = float(slot.get("duration"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise TemplateFlowError(
                422, f"Template slot {idx} duration is not a number")
        if not math.isfinite(dur) or dur <= 0:
            raise TemplateFlowError(
                422, f"Template slot {idx} has no real duration")
        slot["duration"] = dur
    slots.sort(key=lambda s: s["slot_index"])
    return slots


def _aspect(width: Optional[int], height: Optional[int]) -> tuple[Optional[str], Optional[float]]:
    if not width or not height:
        return None, None
    g = gcd(int(width), int(height)) or 1
    return f"{int(width) // g}:{int(height) // g}", float(width) / float(height)


def _parse_aspect(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    if isinstance(value, str) and ":" in value:
        try:
            w, h = value.split(":", 1)
            return float(w) / float(h)
        except (ValueError, ZeroDivisionError):
            return None
    return None


# --------------------------------------------------------------------------
# 1. Extract a template from a reference video
# --------------------------------------------------------------------------

def _assign_roles(salience: list[float]) -> list[str]:
    """hook / development / climax / resolution by position + salience."""
    n = len(salience)
    if n == 1:
        return ["hook"]
    if n == 2:
        return ["hook", "resolution"]
    roles = ["development"] * n
    roles[0] = "hook"
    roles[-1] = "resolution"
    middle = list(range(1, n - 1))
    if any(salience[i] > 0 for i in middle):
        climax = max(middle, key=lambda i: (salience[i], i))
    else:
        # No perception signal: climax at ~70% through the video.
        climax = min(middle, key=lambda i: abs(i / (n - 1) - 0.7))
    roles[climax] = "climax"
    return roles


async def extract_template_from_video(
    db: AsyncSession,
    user: User,
    *,
    project_id: uuid.UUID,
    media_asset_id: uuid.UUID,
    name: str,
    description: Optional[str] = None,
    is_public: bool = False,
    run_analysis: bool = True,
) -> dict[str, Any]:
    project = await _get_owned_project(db, project_id, user)
    asset = (
        await db.execute(
            select(MediaAsset).where(
                MediaAsset.id == media_asset_id,
                MediaAsset.project_id == project.id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise TemplateFlowError(404, "Media asset not found in project")
    if asset.media_type != MediaType.VIDEO:
        raise TemplateFlowError(
            422, "Template source must be a video asset (photos/audio have no shots)"
        )
    if not name or not name.strip():
        raise TemplateFlowError(422, "Template name is required")

    warnings: list[str] = [BEAT_DETECTION_LIMIT]

    async def load_shots() -> list[VideoShot]:
        return list(
            (
                await db.execute(
                    select(VideoShot)
                    .where(VideoShot.media_asset_id == asset.id)
                    .order_by(VideoShot.shot_index, VideoShot.start_time)
                )
            ).scalars().all()
        )

    shots = await load_shots()
    triggered_analysis = False
    if not shots and run_analysis:
        triggered_analysis = True
        try:
            # Reuse the existing analysis pipeline (shot detection only).
            # It manages its own sessions; re-read rows afterwards.
            from app.services.media_analysis import get_media_analysis_service

            await get_media_analysis_service().analyze_media(
                asset.id, ["shot_detection"]
            )
            await db.refresh(asset)
        except Exception as exc:  # analysis is best-effort, never a 500 here
            warnings.append(f"shot analysis failed: {exc}")
        shots = await load_shots()

    # Shot windows: real analysis rows, else one honest fallback slot.
    windows: list[dict[str, Any]] = []
    if shots:
        for shot in shots:
            start, end = float(shot.start_time), float(shot.end_time)
            if end <= start:
                continue
            windows.append(
                {"start": start, "end": end, "cinematic_type": (
                    shot.cinematic_type.value if shot.cinematic_type else None
                ), "confidence": shot.confidence}
            )
    if not windows:
        duration = float(asset.duration or 0.0)
        if duration <= 0:
            raise TemplateFlowError(
                422,
                "No shot analysis and no known duration for this video; "
                "run analysis on the asset first, then extract the template",
            )
        warnings.append(
            "no shot analysis available; template is a single slot spanning "
            "the whole video duration"
        )
        windows = [{"start": 0.0, "end": duration, "cinematic_type": None,
                    "confidence": None}]

    events = list(
        (
            await db.execute(
                select(PerceptionEvent)
                .where(PerceptionEvent.media_asset_id == asset.id)
                .order_by(PerceptionEvent.start_time)
            )
        ).scalars().all()
    )
    if not events:
        warnings.append(
            "no perception events for this video; slot themes/text are empty "
            "(run perception on the asset to ground them)"
        )

    aspect_ratio, _ = _aspect(asset.width, asset.height)
    salience: list[float] = []
    slot_extras: list[dict[str, Any]] = []
    for win in windows:
        overlapping = [
            e for e in events
            if e.start_time < win["end"] and e.end_time > win["start"]
        ]
        label_weights: dict[str, float] = {}
        for e in overlapping:
            if e.kind == "object_detection" and e.label:
                _k = e.label.lower()
                label_weights[_k] = label_weights.get(_k, 0.0) + float(e.confidence or 0.5)
        ranked = [label for label, _ in sorted(label_weights.items(), key=lambda kv: -kv[1])[:3]]
        ocr = [
            e for e in overlapping
            if e.kind == "ocr_text" and e.text and e.text.strip()
        ]
        # Confidence-weighted length: a long low-confidence watermark /
        # gibberish must not beat a short confident title (P3-12).
        ocr.sort(key=lambda e: (
            float(e.confidence or 0.0)
            * min(len((e.text or "").strip()), 40) ** 0.5,
            len((e.text or "").strip())), reverse=True)
        text_placeholder = (ocr[0].text or "").strip() if ocr else None
        salience.append(sum(label_weights.values()) + (0.5 if ocr else 0.0))
        slot_extras.append({
            "target_theme": ranked[0] if ranked else None,
            "target_labels": ranked,
            "text_placeholder": text_placeholder,
        })

    roles = _assign_roles(salience)
    slots: list[dict[str, Any]] = []
    for i, (win, extra, role) in enumerate(zip(windows, slot_extras, roles)):
        slots.append({
            "slot_index": i,
            "role": role,
            "start": round(win["start"], 3),
            "end": round(win["end"], 3),
            "duration": round(win["end"] - win["start"], 3),
            "aspect_ratio": aspect_ratio,
            "width": asset.width,
            "height": asset.height,
            "target_theme": extra["target_theme"],
            "target_labels": extra["target_labels"],
            "text_placeholder": extra["text_placeholder"],
            "cinematic_type": win["cinematic_type"],
            "salience": round(salience[i], 3),
            "transition": dict(_DEFAULT_TRANSITION),
            "effect": None,
            "color": {},
        })

    beatmap = [s["start"] for s in slots] + [slots[-1]["end"]]
    global_effects: dict[str, Any] = {
        "color": {},
        "effects": [],
        "transitions": dict(_DEFAULT_TRANSITION),
        "source": {
            "kind": "template_upload_flow",
            "project_id": str(project.id),
            "media_asset_id": str(asset.id),
            "width": asset.width,
            "height": asset.height,
            "aspect_ratio": aspect_ratio,
            "shot_count": len(shots),
            "perception_event_count": len(events),
            "beatmap_source": "shot_boundaries",
            "beat_detection_limit": BEAT_DETECTION_LIMIT,
        },
    }
    template = VideoTemplate(
        name=name.strip(),
        description=description,
        beatmap=beatmap,
        media_slots=slots,
        global_effects=global_effects,
        is_public=bool(is_public),
        created_by=user.id,
        project_id=project.id,
    )
    db.add(template)
    await db.commit()
    await db.refresh(template)
    return {
        "template": serialize_template(template),
        "warnings": warnings,
        "analysis": {
            "shots_used": len(windows),
            "shot_rows": len(shots),
            "perception_events": len(events),
            "ocr_text_slots": sum(1 for s in slots if s["text_placeholder"]),
            "triggered_analysis": triggered_analysis,
            "beatmap_source": "shot_boundaries",
        },
    }


# --------------------------------------------------------------------------
# 2. Match project media into template slots
# --------------------------------------------------------------------------

def score_asset_for_slot(
    slot: dict[str, Any], asset: MediaAsset, asset_labels: set[str]
) -> tuple[float, dict[str, float]]:
    """Deterministic 0..1 fit score with a per-factor breakdown."""
    breakdown: dict[str, float] = {}

    targets = {str(t).lower() for t in (slot.get("target_labels") or [])}
    if slot.get("target_theme"):
        targets.add(str(slot["target_theme"]).lower())
    if targets:
        breakdown["label_overlap"] = 0.45 * len(targets & asset_labels) / len(targets)
    else:
        breakdown["label_overlap"] = 0.225  # neutral: slot asks for nothing

    slot_ar = _parse_aspect(slot.get("aspect_ratio"))
    _, asset_ar = _aspect(asset.width, asset.height)
    if slot_ar and asset_ar:
        closeness = 1.0 - min(1.0, abs(math.log(asset_ar / slot_ar)) / math.log(4.0))
        breakdown["aspect"] = 0.20 * closeness
    else:
        breakdown["aspect"] = 0.10  # unknown dims: neutral

    slot_dur = float(slot.get("duration") or 0.0)
    if asset.media_type == MediaType.IMAGE:
        breakdown["duration"] = 0.25  # a photo fills any slot (Ken Burns)
    elif asset.duration and slot_dur > 0:
        asset_dur = float(asset.duration)
        if asset_dur >= slot_dur:
            breakdown["duration"] = 0.25 * (0.7 + 0.3 * slot_dur / asset_dur)
        else:
            breakdown["duration"] = 0.25 * 0.7 * asset_dur / slot_dur
    else:
        breakdown["duration"] = 0.125  # unknown duration: neutral

    breakdown["media_type"] = 0.10 if asset.media_type == MediaType.VIDEO else 0.07
    return round(sum(breakdown.values()), 4), {k: round(v, 4) for k, v in breakdown.items()}


async def _asset_labels(
    db: AsyncSession, asset_ids: list[uuid.UUID]
) -> dict[uuid.UUID, set[str]]:
    labels: dict[uuid.UUID, set[str]] = {aid: set() for aid in asset_ids}
    if not asset_ids:
        return labels
    rows = (
        await db.execute(
            select(PerceptionEvent.media_asset_id, PerceptionEvent.label).where(
                PerceptionEvent.media_asset_id.in_(asset_ids),
                PerceptionEvent.kind == "object_detection",
            )
        )
    ).all()
    for asset_id, label in rows:
        if label:
            labels.setdefault(asset_id, set()).add(label.lower())
    return labels


def _normalise_texts(
    texts: Optional[dict[Any, Any]], slots: list[dict[str, Any]]
) -> dict[int, str]:
    valid = {int(s["slot_index"]) for s in slots}
    out: dict[int, str] = {}
    for key, value in (texts or {}).items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            raise TemplateFlowError(422, f"Invalid text slot_index: {key!r}")
        if idx not in valid:
            raise TemplateFlowError(422, f"Text for unknown slot_index {idx}")
        if value is not None and str(value).strip():
            out[idx] = str(value).strip()
    return out


async def match_template_media(
    db: AsyncSession,
    user: User,
    *,
    template_id: uuid.UUID,
    project_id: uuid.UUID,
    media_asset_ids: list[uuid.UUID],
    texts: Optional[dict[Any, Any]] = None,
) -> dict[str, Any]:
    template = await get_visible_template(db, template_id, user)
    project = await _get_owned_project(db, project_id, user)
    slots = _slots_of(template)
    text_map = _normalise_texts(texts, slots)

    unique_ids = list(dict.fromkeys(media_asset_ids))
    assets = await _get_project_assets(db, project.id, unique_ids)
    missing = [str(a) for a in unique_ids if a not in assets]
    if missing:
        raise TemplateFlowError(
            404, {"message": "Media assets not found in project", "media_asset_ids": missing}
        )
    warnings: list[str] = []
    usable: list[MediaAsset] = []
    for aid in unique_ids:
        asset = assets[aid]
        if asset.media_type == MediaType.AUDIO:
            warnings.append(
                f"asset {aid} is audio and cannot fill a visual slot; excluded"
            )
        else:
            usable.append(asset)

    labels = await _asset_labels(db, [a.id for a in usable])
    # Global greedy: best (slot, asset) pair first, no asset reuse.
    pairs: list[tuple[float, int, str, uuid.UUID, dict[str, float]]] = []
    for slot in slots:
        for asset in usable:
            score, breakdown = score_asset_for_slot(slot, asset, labels[asset.id])
            pairs.append((score, int(slot["slot_index"]), str(asset.id), asset.id, breakdown))
    pairs.sort(key=lambda p: (-p[0], p[1], p[2]))

    chosen: dict[int, dict[str, Any]] = {}
    used: set[uuid.UUID] = set()
    for score, slot_index, _sid, asset_id, breakdown in pairs:
        if slot_index in chosen or asset_id in used:
            continue
        asset = assets[asset_id]
        chosen[slot_index] = {
            "slot_index": slot_index,
            "media_asset_id": str(asset_id),
            "media_type": asset.media_type.value,
            "score": score,
            "score_breakdown": breakdown,
            "matched_labels": sorted(
                {str(t).lower() for t in (
                    next(s for s in slots if int(s["slot_index"]) == slot_index)
                    .get("target_labels") or []
                )} & labels[asset_id]
            ),
        }
        used.add(asset_id)

    assignments = [chosen[int(s["slot_index"])] for s in slots
                   if int(s["slot_index"]) in chosen]
    unfilled = [int(s["slot_index"]) for s in slots
                if int(s["slot_index"]) not in chosen]
    if unfilled:
        warnings.append(
            f"insufficient usable media: {len(usable)} asset(s) for "
            f"{len(slots)} slot(s); unfilled slots {unfilled} "
            "(assets are not reused)"
        )
    return {
        "template_id": str(template.id),
        "project_id": str(project.id),
        "assignments": assignments,
        "unfilled_slots": unfilled,
        "warnings": warnings,
        "texts": {str(k): v for k, v in text_map.items()},
        "slots": slots,
    }


# --------------------------------------------------------------------------
# 3. Generate a timeline from a template + assignments
# --------------------------------------------------------------------------

def _clean_effects(raw: Any, warnings: list[str]) -> list[dict[str, Any]]:
    effects: list[dict[str, Any]] = []
    for eff in raw or []:
        if not isinstance(eff, dict):
            continue
        etype = str(eff.get("type") or eff.get("effect_type") or "").upper().replace("-", "_")
        if etype in KNOWN_EFFECT_TYPES:
            effects.append({**eff, "type": etype})
        elif etype:
            warnings.append(f"effect {etype} is not rendered by the compiler; dropped")
    return effects


async def generate_timeline_from_template(
    db: AsyncSession,
    user: User,
    *,
    template_id: uuid.UUID,
    project_id: uuid.UUID,
    assignments: Optional[list[dict[str, Any]]] = None,
    media_asset_ids: Optional[list[uuid.UUID]] = None,
    texts: Optional[dict[Any, Any]] = None,
    use_placeholder_text: bool = False,
    audio_asset_id: Optional[uuid.UUID] = None,
    beat_sync: bool = False,
    background: Optional[dict[str, Any]] = None,
    background_scope: str = "all",
    background_slot: Optional[int] = None,
    background_asset_id: Optional[uuid.UUID] = None,
    animation: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    template = await get_visible_template(db, template_id, user)
    project = await _get_owned_project(db, project_id, user)
    slots = _slots_of(template)
    slot_by_index = {int(s["slot_index"]): s for s in slots}
    text_map = _normalise_texts(texts, slots)
    warnings: list[str] = []
    # User background (har template par): pehle validate/resolve,
    # galat rang/file par saaf 422 -- timeline aadha nahi banta.
    try:
        bg_cfg = await resolve_background(
            db, project.id, clean_background(background),
            background_asset_id=background_asset_id)
    except BackgroundError as exc:
        raise TemplateFlowError(
            exc.status_code, exc.detail) from None
    # Animation default ON mazedaar (video sad/static na lage);
    # user Animation section se band/slow/tez kar sakta hai.
    try:
        anim_cfg = resolve_animation_config(animation)
    except AnimationError as exc:
        raise TemplateFlowError(
            exc.status_code, exc.detail) from None

    if assignments:
        if media_asset_ids:
            warnings.append("both assignments and media_asset_ids given; assignments win")
        assignment_map: dict[int, uuid.UUID] = {}
        for entry in assignments:
            try:
                idx = int(entry["slot_index"])
                aid = uuid.UUID(str(entry["media_asset_id"]))
            except (KeyError, TypeError, ValueError):
                raise TemplateFlowError(422, f"Invalid assignment: {entry!r}")
            if idx not in slot_by_index:
                raise TemplateFlowError(422, f"Assignment for unknown slot_index {idx}")
            if idx in assignment_map:
                raise TemplateFlowError(422, f"Duplicate assignment for slot {idx}")
            assignment_map[idx] = aid
    elif media_asset_ids:
        matched = await match_template_media(
            db, user, template_id=template_id, project_id=project_id,
            media_asset_ids=media_asset_ids, texts=texts,
        )
        warnings.extend(matched["warnings"])
        assignment_map = {
            a["slot_index"]: uuid.UUID(a["media_asset_id"])
            for a in matched["assignments"]
        }
    else:
        raise TemplateFlowError(
            422, "Provide assignments or media_asset_ids to generate a timeline"
        )

    unfilled = [i for i in slot_by_index if i not in assignment_map]
    if unfilled:
        raise TemplateFlowError(422, {
            "message": "Cannot generate: slots have no assigned media "
                       "(assets are not reused to fill gaps)",
            "unfilled_slots": sorted(unfilled),
        })

    assets = await _get_project_assets(db, project.id, list(assignment_map.values()))
    missing = [str(a) for a in assignment_map.values() if a not in assets]
    if missing:
        raise TemplateFlowError(
            404, {"message": "Media assets not found in project", "media_asset_ids": missing}
        )
    reused = [str(a) for a, c in Counter(assignment_map.values()).items() if c > 1]
    if reused:
        warnings.append(f"explicit assignments reuse asset(s) {reused} across slots")

    global_effects = template.global_effects or {}
    global_transition = global_effects.get("transitions") or _DEFAULT_TRANSITION
    global_color = {
        k: v for k, v in (global_effects.get("color") or {}).items()
        if k in _COLOR_KEYS
    }
    global_effect_list = _clean_effects(global_effects.get("effects"), warnings)

    # Per-slot clip durations (video trimmed to slot; photo fills the slot).
    plan: list[dict[str, Any]] = []
    for slot in slots:
        idx = int(slot["slot_index"])
        asset = assets[assignment_map[idx]]
        if asset.media_type == MediaType.AUDIO:
            raise TemplateFlowError(
                422, f"Slot {idx}: audio asset cannot fill a visual slot"
            )
        slot_dur = float(slot["duration"])
        if asset.media_type == MediaType.VIDEO and asset.duration:
            clip_dur = min(slot_dur, float(asset.duration))
            if clip_dur < slot_dur - 1e-6:
                warnings.append(
                    f"slot {idx}: video is {float(asset.duration):.2f}s, shorter "
                    f"than the {slot_dur:.2f}s slot; clip shortened to "
                    f"{clip_dur:.2f}s (no slow-motion stretch)"
                )
        else:
            clip_dur = slot_dur
        plan.append({"slot": slot, "asset": asset, "duration": max(clip_dur, 0.05)})

    # User-uploaded audio + beat-synced cuts.  The audio must already
    # be a project asset (uploaded by the user; rights are theirs --
    # the app never fetches trending/copyrighted songs).
    user_audio = None
    beat_info: Optional[dict[str, Any]] = None
    if audio_asset_id is not None:
        user_audio = (await _get_project_assets(
            db, project.id, [audio_asset_id])).get(audio_asset_id)
        if user_audio is None:
            raise TemplateFlowError(
                404, "Audio asset is project me nahi mila")
        if user_audio.media_type != MediaType.AUDIO:
            raise TemplateFlowError(
                422, "audio_asset_id ek audio file hona chahiye "
                     f"(ye {user_audio.media_type.value} hai)")
    if beat_sync and user_audio is None:
        warnings.append(
            "beat_sync manga gaya par audio upload nahi hai; cuts beat "
            "par snap nahi hue (apna audio upload karke audio_asset_id do)")
    if beat_sync and user_audio is not None:
        import asyncio as _asyncio
        from pathlib import Path as _Path

        from app.services.beat_detection import (
            detect_beats, snap_boundaries_to_beats)
        from app.services.storage import get_storage_service

        audio_path = _Path(get_storage_service().get_path(
            user_audio.storage_key))
        if not audio_path.is_file():
            warnings.append(
                "audio file local storage me nahi mili (S3?); beat "
                "detection skip, audio track phir bhi lagega")
        else:
            try:
                beat_info = await _asyncio.to_thread(
                    detect_beats, str(audio_path))
            except Exception as exc:  # decode failure: honest, no snap
                warnings.append(f"beat detection fail: {exc}")
                beat_info = None
            if beat_info and beat_info.get("beats"):
                snapped, report = snap_boundaries_to_beats(
                    [item["duration"] for item in plan],
                    beat_info["beats"])
                for item, new_dur in zip(plan, snapped):
                    # Snap ke baad duration asset se bada na ho (P2-10).
                    asset = item["asset"]
                    if asset.media_type == MediaType.VIDEO and asset.duration \
                            and new_dur > float(asset.duration):
                        warnings.append(
                            f"slot {item['slot']['slot_index']}: beat snap "
                            f"{new_dur:.2f}s asset duration "
                            f"{float(asset.duration):.2f}s se bada tha, "
                            "clamp kiya")
                        new_dur = float(asset.duration)
                    item["duration"] = max(0.05, new_dur)
                beat_info["snap_report"] = report
                n_snap = sum(1 for r in report if r["snapped"])
                warnings.append(
                    f"beat sync: {float(beat_info.get('bpm') or 0):g} BPM mila, "
                    f"{n_snap}/{len(report)} cuts beat par snap hue")
            elif beat_info:
                warnings.append(
                    "beat detection: " + str(beat_info.get("reason")))

    # Transitions between adjacent slots.  "none" is an explicit
    # hard cut; the compiler chain handles mixed hard-cut/fade.
    transitions: list[Optional[dict[str, Any]]] = []
    _KNOWN_TRANSITIONS = {
        "fade", "dissolve", "wipe_left", "wipe_right", "slide_left",
        "slide_right", "wipeleft", "wiperight", "slideleft", "slideright",
        "cube_flip", "cubeflip", "page_turn", "pageturn",
        "perspective_zoom", "zoom_in", "zoomin", "circle_open",
        "hard_cut", "cut", "radial", "none", "zoom_punch",
        "whip_pan", "whip_pan_right", "spin", "pixelize",
        "circle_close", "slide_up", "slide_down"}
    for i in range(len(plan) - 1):
        raw = plan[i]["slot"].get("transition") or global_transition
        if isinstance(raw, str):
            raw = {"type": raw, "duration": 0.5}
        if not isinstance(raw, dict):
            raw = dict(_DEFAULT_TRANSITION)
        ttype = str(raw.get("type") or raw.get("transition_type") or "fade").lower()
        if ttype not in _KNOWN_TRANSITIONS:
            warnings.append(
                f"unknown transition {ttype!r} slot {i} par fade kar diya")
            ttype = "fade"
        if ttype in ("none", "hard_cut", "cut"):
            # Compiler mixed none+fade ko 1-frame hard cut se chalata
            # hai; pehle ye fade me coerce hokar timing badal deta tha.
            transitions.append({"type": "hard_cut", "duration": 0.0})
        else:
            try:
                tdur = float(raw.get("duration")
                             or raw.get("duration_seconds") or 0.5)
            except (TypeError, ValueError):
                raise TemplateFlowError(
                    422, f"Slot {i} transition duration is not a number")
            if not math.isfinite(tdur) or tdur <= 0:
                raise TemplateFlowError(
                    422, f"Slot {i} transition duration must be positive")
            tdur = min(tdur, 0.45 * min(plan[i]["duration"],
                                        plan[i + 1]["duration"]))
            transitions.append({"type": ttype,
                                "duration": round(max(tdur, 0.05), 3)})
    # Animation: hard-cut slot badlav animated transition se ho
    # (zoom punch/whip pan/cube), clip duration me compensate
    # karke taaki slot start + total advertised exact rahe.
    # Nested-zoom slot seamless loop hai, wahan hard cut rahega.
    for i in range(len(transitions)):
        if beat_info and beat_info.get("beats"):
            break  # beat cut hard hi rahega, samay na bigde
        current = transitions[i]
        if current is None or current["type"] != "hard_cut":
            continue
        if plan[i]["slot"].get("nested_zoom"):
            continue
        trans_anim = animated_transition(
            anim_cfg, i, plan[i]["duration"],
            plan[i + 1]["duration"])
        if not trans_anim:
            continue
        asset = plan[i]["asset"]
        if asset.media_type == MediaType.VIDEO and asset.duration \
                and plan[i]["duration"] + trans_anim["duration"] \
                > float(asset.duration):
            continue  # footage kam: hard cut sahi
        plan[i]["duration"] = round(
            plan[i]["duration"] + trans_anim["duration"], 3)
        transitions[i] = trans_anim
    if beat_info and beat_info.get("beats"):
        # A crossfade straddling the beat blurs the cut the beat sync
        # just placed; beat-synced templates cut hard on the beat.
        if any(t and t["type"] != "hard_cut" for t in transitions):
            warnings.append(
                "beat sync ke liye transitions hard cut kar diye "
                "(xfade beat ko dhundla kar deta)")
        transitions = [{"type": "hard_cut", "duration": 0.0}
                       for _ in transitions]

    clips: list[dict[str, Any]] = []
    graphics_layers: list[dict[str, Any]] = []
    cursor = 0.0
    for i, item in enumerate(plan):
        slot, asset, dur = item["slot"], item["asset"], item["duration"]
        idx = int(slot["slot_index"])
        props: dict[str, Any] = {
            "slot_index": idx,
            "role": slot.get("role"),
            "media_type": asset.media_type.value,
            "aspect_ratio": slot.get("aspect_ratio"),
        }
        slot_color = {k: v for k, v in (slot.get("color") or {}).items()
                      if k in _COLOR_KEYS}
        if slot_color:
            props["color_grading"] = slot_color
        effects = list(global_effect_list)
        if slot.get("effect"):
            effects.extend(_clean_effects(
                slot["effect"] if isinstance(slot["effect"], list) else [slot["effect"]],
                warnings,
            ))
        if effects:
            props["effects"] = effects
        if slot.get("punch_in") and asset.media_type == MediaType.VIDEO:
            props["punch_in"] = slot["punch_in"]
        source_dur = dur
        if slot.get("speed_ramp") and not asset.audio_codec \
                and asset.media_type == MediaType.VIDEO:
            # Ramp output == slot duration ke liye source span shrink
            # karo (auto-editor jaisa); warna ramp ka end trim ho
            # jata tha (audit P2-10).
            ramp = slot["speed_ramp"]
            try:
                factor = sum(
                    f / v for f, v in zip(
                        ramp["segments"],
                        (ramp["start"], ramp["mid"], ramp["end"])))
                need = dur / factor
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                need = None
                warnings.append(f"slot {idx}: speed_ramp invalid, skip kiya")
            if need is not None:
                avail = float(asset.duration) if asset.duration else need
                if avail >= need:
                    source_dur = need
                    props["speed_ramp"] = ramp
                else:
                    warnings.append(
                        f"slot {idx}: speed ramp ke liye {need:.2f}s "
                        f"source chahiye par asset {avail:.2f}s hai; "
                        "ramp skip kiya")
        if slot.get("genre"):
            props["genre"] = slot["genre"]
        if asset.media_type == MediaType.IMAGE and slot.get("nested_zoom"):
            # Photo-inside-photo: masked nested composite + seamless
            # loop zoom in the compiler (not Ken Burns).
            props["nested_zoom"] = slot["nested_zoom"]
            props.pop("punch_in", None)
        elif asset.media_type == MediaType.IMAGE:
            # Compiler zoompans still images; ken_burns props drive it.
            props["ken_burns"] = {"zoom_start": 1.0,
                                  "zoom_end": 1.25 if slot.get("punch_in")
                                  else 1.15}
        elif slot.get("nested_zoom"):
            warnings.append(
                f"slot {idx}: nested zoom sirf photo par hota hai; "
                "video par normal clip lagega")
        # All-hard-cut timelines carry no transition prop (overlay
        # path); mixed timelines carry explicit hard_cut so the
        # compiler chain includes every clip.
        if i < len(transitions) and transitions[i] is not None and any(
                t and t["type"] != "hard_cut" for t in transitions):
            props["transition"] = transitions[i]

        text = text_map.get(idx)
        if text is None and use_placeholder_text:
            text = slot.get("text_placeholder")
        if text:
            props["text_overlay"] = {"text": text, "slot_index": idx}
            # Slot text_plan placeholder ke liye bana tha; user ke
            # asal text par recompute karo (audit P2-8).
            tp = rb.text_plan(
                text, genre=slot.get("genre") or "general",
                role=slot.get("role") or "scene")
            if tp.get("truncated"):
                warnings.append(
                    f"slot {idx}: text lamba hai, poora rakha "
                    "(compiler wrap karega, kata nahi)")
            # Exact segment-boundary sync: the visible segment ends
            # where the next clip starts (cursor + dur - overlap),
            # NOT at cursor + dur -- the old duration ran the slot
            # text through the whole xfade into the next segment.
            _trans_out = transitions[i] if i < len(transitions) else None
            overlap_out = float(_trans_out["duration"]) if _trans_out else 0.0
            seg_start = round(cursor, 3)
            seg_end = round(cursor + dur - overlap_out, 3)
            graphics_layers.append({
                "id": str(uuid.uuid4()),
                "layer_type": "text",
                "content": text,
                "start_time": seg_start,
                "end_time": seg_end,
                "duration": round(seg_end - seg_start, 3),
                "font_size": tp["font_size"],
                "font_color": "#FFFFFF",
                "font_family": "Arial",
                "position_x": 0.5,
                "position_y": tp["position_y"],
                "background_color": None,
                "opacity": 1.0,
                "animation": tp["animation"],
            })
        elif slot.get("text_placeholder"):
            warnings.append(
                f"slot {idx} has a text placeholder "
                f"({slot['text_placeholder']!r}) but no text was provided; "
                "no text layer generated"
            )

        clips.append({
            "id": str(uuid.uuid4()),
            "type": "video",
            "source": {
                "media_asset_id": str(asset.id),
                "storage_key": asset.storage_key,
            },
            "source_start": 0.0,
            "source_end": round(source_dur, 3),
            "source_duration": round(source_dur, 3),
            "timeline_start": round(cursor, 3),
            "timeline_duration": round(dur, 3),
            "timeline_end": round(cursor + dur, 3),
            "sequence_order": idx,
            "properties": props,
        })
        _tr = transitions[i] if i < len(transitions) else None
        overlap = _tr["duration"] if _tr else 0.0
        cursor += dur - overlap
    total_duration = clips[-1]["timeline_end"] if clips else 0.0
    if bg_cfg:
        try:
            applied = apply_background(
                clips, bg_cfg, scope=background_scope,
                slot_index=background_slot)
        except BackgroundError as exc:
            raise TemplateFlowError(
                exc.status_code, exc.detail) from None
        warnings.append(
            describe_background(bg_cfg)
            + (f" — poori video ke {applied} slot par"
               if background_scope == "all"
               else f" — sirf slot {background_slot} par"))

    applied_anim = apply_animation(clips, graphics_layers, anim_cfg)
    warnings.append(
        describe_animation(anim_cfg)
        + f" — {applied_anim} slot par")
    source = global_effects.get("source") or {}
    width = source.get("width") or (slots[0].get("width") if slots else None)
    height = source.get("height") or (slots[0].get("height") if slots else None)
    _ASPECT_SIZES = {"9:16": (1080, 1920), "16:9": (1920, 1080),
                     "1:1": (1080, 1080), "4:5": (1080, 1350),
                     "4:3": (1440, 1080), "3:4": (1080, 1440)}
    slot_aspect = str(slots[0].get("aspect_ratio") or "") if slots else ""
    if not width or not height:
        # Exact aspect map: 1:1 ko 1920x1080 aur 4:5 ko 1080x1920
        # milta tha pehle (audit P2-10).
        if slot_aspect in _ASPECT_SIZES:
            width, height = _ASPECT_SIZES[slot_aspect]
        else:
            ar = _parse_aspect(slot_aspect)
            if ar:
                # Long side 1920, dusri side aspect se, even round.
                if ar >= 1:
                    width, height = 1920, max(2, round(1920 / ar / 2) * 2)
                else:
                    width, height = max(2, round(1920 * ar / 2) * 2), 1920
            else:
                width, height = 1920, 1080
    # Extracted odd size (719x1279) seedha resolution ban kar libx264
    # fail karta tha; even round karo.
    width = max(2, int(round(float(width) / 2)) * 2)
    height = max(2, int(round(float(height) / 2)) * 2)

    timeline_json: dict[str, Any] = {
        "version": 1,
        "schema": TIMELINE_SCHEMA,
        "template_id": str(template.id),
        "template_name": template.name,
        "resolution_width": int(width),
        "resolution_height": int(height),
        "aspect_ratio": slots[0].get("aspect_ratio") if slots else None,
        "duration": round(total_duration, 3),
        "total_duration": round(total_duration, 3),
        "tracks": [{
            "id": "video-1", "type": "video", "track_index": 0, "clips": clips,
        }],
        "graphics_layers": graphics_layers,
        "beatmap": template.beatmap,
        "global_effects": global_effects,
        "metadata": {
            "director": {
                "mode": "template_flow",
                "template_id": str(template.id),
                "template_name": template.name,
                "assignments": [
                    {"slot_index": int(s["slot_index"]),
                     "media_asset_id": str(assignment_map[int(s["slot_index"])])}
                    for s in slots
                ],
            }
        },
    }
    if global_color:
        timeline_json["color_settings"] = global_color
    # User-uploaded audio wins over template audio.  It is trimmed /
    # looped by the compiler to the timeline length; source range is
    # clamped to the real file so the compiler never reads past EOF.
    if user_audio is not None:
        src_len = float(user_audio.duration or total_duration)
        # Loop short audio with repeated clips (a single clip with
        # source < timeline would be tempo-stretched by the compiler).
        audio_clips = []
        cursor_a, order = 0.0, 0
        if src_len <= 0:
            src_len = total_duration
        while cursor_a < total_duration - 1e-6 and order < 1000:
            seg = min(src_len, total_duration - cursor_a)
            audio_clips.append({
                "id": str(uuid.uuid4()), "type": "audio",
                "source": {"media_asset_id": str(user_audio.id),
                           "storage_key": user_audio.storage_key},
                "source_start": 0.0,
                "source_end": round(seg, 3),
                "source_duration": round(seg, 3),
                "timeline_start": round(cursor_a, 3),
                "timeline_duration": round(seg, 3),
                "timeline_end": round(cursor_a + seg, 3),
                "sequence_order": order,
                "properties": {
                    "role": "background_music",
                    "source": "user_upload",
                    "filename": user_audio.original_filename,
                    "beat_sync": bool(beat_info and beat_info.get("beats")),
                    "bpm": (beat_info or {}).get("bpm"),
                },
            })
            cursor_a += seg
            order += 1
        if cursor_a < total_duration - 1e-6:
            warnings.append(
                f"audio bahut chhota hai ({src_len:g}s); "
                f"{cursor_a:g}s ke baad silence hoga (loop cap)")
        timeline_json["tracks"].append({
            "id": "audio-1", "type": "audio", "track_index": 1,
            "clips": audio_clips,
        })
        if beat_info is not None:
            timeline_json["metadata"]["director"]["beat_sync"] = {
                k: beat_info.get(k) for k in
                ("bpm", "beats", "confidence", "method", "snap_report")}
            timeline_json["beatmap"] = beat_info.get("beats") or timeline_json["beatmap"]
    # Template background audio, when the template carries one and it
    # belongs to this project (compiler mixes explicit audio tracks only).
    elif template.audio_asset_id:
        audio = assets.get(template.audio_asset_id) or (
            await _get_project_assets(db, project.id, [template.audio_asset_id])
        ).get(template.audio_asset_id)
        if audio is not None:
            # Source range asset duration par clamp + loop; chhota
            # audio EOF ke paar nahi padhega (audit P2-10).
            src_len = float(audio.duration or total_duration)
            if src_len <= 0:
                src_len = total_duration
            audio_clips = []
            cursor_a, order = 0.0, 0
            while cursor_a < total_duration - 1e-6 and order < 1000:
                seg = min(src_len, total_duration - cursor_a)
                audio_clips.append({
                    "id": str(uuid.uuid4()), "type": "audio",
                    "source": {"media_asset_id": str(audio.id),
                               "storage_key": audio.storage_key},
                    "source_start": 0.0,
                    "source_end": round(seg, 3),
                    "source_duration": round(seg, 3),
                    "timeline_start": round(cursor_a, 3),
                    "timeline_duration": round(seg, 3),
                    "timeline_end": round(cursor_a + seg, 3),
                    "sequence_order": order,
                    "properties": {"role": "background_music"},
                })
                cursor_a += seg
                order += 1
            if cursor_a < total_duration - 1e-6:
                warnings.append(
                    "template audio bahut chhota hai; "
                    f"{cursor_a:g}s ke baad silence hoga (loop cap)")
            timeline_json["tracks"].append({
                "id": "audio-1", "type": "audio", "track_index": 1,
                "clips": audio_clips,
            })
        else:
            warnings.append(
                "template audio asset is not in this project; skipped"
            )

    # Rulebook: music duck gain + synthesized SFX (labelled) per slot cue.
    genre = (global_effects.get("genre")
             or (slots[0].get("genre") if slots else None) or "general")
    duck_db = float(global_effects.get("duck_db")
                    or rb.profile(genre)["duck_db"])
    for track in timeline_json["tracks"]:
        for clip in track["clips"]:
            if clip["properties"].get("role") == "background_music":
                clip["properties"]["volume"] = rb.duck_gain(duck_db)
                clip["properties"]["duck_db"] = duck_db
                clip["properties"]["music_bpm_range"] = \
                    global_effects.get("music_bpm_range") or \
                    list(rb.profile(genre)["bpm"])
    climax_start = next((c["timeline_start"] for c in clips
                         if c["properties"].get("role") == "climax"), None)
    sfx_cues = rb.sfx_plan(
        [c["timeline_start"] for c in clips[1:]],
        text_times=[g["start_time"] for g in graphics_layers],
        reveal_time=climax_start, genre=genre,
        total_seconds=total_duration)
    if sfx_cues:
        from app.services.sfx_assets import (
            ensure_synth_sfx_assets, sfx_timeline_clips,
        )
        sfx_assets = await ensure_synth_sfx_assets(
            db, project.id, [c["kind"] for c in sfx_cues])
        sfx_clips = sfx_timeline_clips(sfx_cues, sfx_assets)
        if sfx_clips:
            timeline_json["tracks"].append({
                "id": "sfx-1", "type": "audio", "track_index": 2,
                "clips": sfx_clips})
        if len(sfx_clips) < len(sfx_cues):
            warnings.append("kuch synthesized SFX storage me nahi likhe gaye")
    timeline_json["audio_settings"] = {
        "master_volume": 1.0, "normalize": True, "ducking": True,
        "duck_db": duck_db,
        "music_bpm_range": list(rb.profile(genre)["bpm"])}
    timeline_json["metadata"]["director"].update({
        "genre": genre, "rulebook": rb.rulebook_summary(genre),
        "sfx_cues": sfx_cues,
        "cover_frame": rb.cover_frame_plan(
            clips, graphics_layers[0]["content"] if graphics_layers else None),
    })

    timeline_json = normalize_timeline(timeline_json)
    errors = validate_timeline(timeline_json)
    if errors:
        raise TemplateFlowError(422, {"message": "Generated timeline is invalid",
                                      "errors": errors})

    version = int(
        (await db.execute(
            select(func.max(Timeline.version_number))
            .where(Timeline.project_id == project.id)
        )).scalar() or 0
    ) + 1
    timeline = Timeline(
        project_id=project.id,
        version_number=version,
        timeline_json=timeline_json,
        total_duration=float(timeline_json["total_duration"]),
        status=TimelineStatus.DRAFT,
    )
    db.add(timeline)
    await db.commit()
    await db.refresh(timeline)
    return {
        "template_id": str(template.id),
        "project_id": str(project.id),
        "timeline_id": str(timeline.id),
        "version_number": version,
        "assignments": [
            {"slot_index": int(s["slot_index"]),
             "media_asset_id": str(assignment_map[int(s["slot_index"])]),
             "media_type": assets[assignment_map[int(s["slot_index"])]].media_type.value}
            for s in slots
        ],
        "warnings": warnings,
        "background": bg_cfg,
        "animation": anim_cfg,
        "timeline": timeline_json,
    }
