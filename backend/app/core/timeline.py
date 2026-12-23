"""Canonical timeline contract shared by AI, editing and rendering.

Canonical render locations (Gap 1 — writers, preview/export resolvers and
the FFmpeg compiler all agree on these, and nothing else is read at render):

* per-clip: ``clip["properties"]`` — ``effects``, ``blend_mode``,
  ``opacity``, ``speed``, ``chroma_key``/``chroma_key_color``, ``color_grading``
  (per-clip colour), ``volume``/``pan``/``muted``, plus the mixer track
  fields lifted by normalisation as ``track_volume``/``track_pan``/
  ``track_muted``/``track_solo_excluded``.
* timeline colour preset: ``timeline["color_settings"]`` (global grade the
  compiler applies after compositing).  Per-clip colour lives in
  ``properties.color_grading``; the two compose.
* mixer master: ``timeline["audio_settings"]["master_volume"]`` /
  ``master_muted``; per-track ``volume``/``pan``/``muted``/``solo`` stay on
  the track for the UI and are lifted into each clip's properties here.

Legacy top-level clip keys (``effects``, ``blend_mode``, ``opacity``,
``chroma_key``, ``color_meta``, ``volume`` ...), legacy timeline
``color_meta``/``clips_color``/``chromakey`` are lifted into the canonical
locations on read — never silently dropped.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable, Mapping


TIMELINE_SCHEMA = "ai-video-director-timeline-v1"


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result >= 0 else default

# Legacy clip top-level keys whose canonical home is clip["properties"].
_LEGACY_CLIP_PROPERTY_KEYS = (
    "blend_mode", "opacity", "chroma_key", "chroma_key_color",
    "volume", "pan", "muted", "solo",
    "position_x", "position_y", "scale_x", "scale_y", "rotation",
    "pip_parent", "fade_in", "fade_out", "eq", "speed",
)
_LEGACY_CLIP_COLOR_KEYS = ("color_meta", "color_settings", "color_grading", "color_correction", "color")


def _canonical_clip_properties(clip: dict[str, Any], track: Mapping[str, Any] | None,
                               *, solo_active: bool, clip_color: Any,
                               timeline_chromakey: Any) -> dict[str, Any]:
    """Lift every legacy render setting on *clip* into ``properties``."""
    props = deepcopy(clip.get("properties")) if isinstance(clip.get("properties"), Mapping) else {}

    # Effects: merge legacy top-level list with canonical list, dedupe by id.
    merged_effects: list[Any] = []
    seen_effect_ids: set[str] = set()
    for source_list in (props.get("effects"), clip.get("effects")):
        if isinstance(source_list, list):
            for eff in source_list:
                eff_id = str(eff.get("id")) if isinstance(eff, Mapping) and eff.get("id") is not None else None
                if eff_id is not None:
                    if eff_id in seen_effect_ids:
                        # Legacy copy may carry a newer enabled flag; replace.
                        merged_effects = [e for e in merged_effects
                                          if not (isinstance(e, Mapping) and str(e.get("id")) == eff_id)]
                    seen_effect_ids.add(eff_id)
                merged_effects.append(deepcopy(eff))
    if merged_effects:
        props["effects"] = merged_effects
    clip.pop("effects", None)

    # Scalar legacy keys: a top-level value was the last legacy write, so it wins.
    for key in _LEGACY_CLIP_PROPERTY_KEYS:
        if key in clip and clip[key] is not None:
            props[key] = deepcopy(clip.pop(key))
        else:
            clip.pop(key, None)

    # Colour: canonical per-clip home is properties.color_grading.
    color_grading: dict[str, Any] = {}
    for legacy in ("color_correction", "color"):
        if isinstance(props.get(legacy), Mapping):
            color_grading.update(deepcopy(dict(props.pop(legacy))))
    if isinstance(props.get("color_grading"), Mapping):
        color_grading.update(deepcopy(dict(props["color_grading"])))
    for legacy in _LEGACY_CLIP_COLOR_KEYS:
        if isinstance(clip.get(legacy), Mapping):
            color_grading.update(deepcopy(dict(clip[legacy])))
        clip.pop(legacy, None)
    if isinstance(clip_color, Mapping):
        color_grading.update(deepcopy(dict(clip_color)))
    if color_grading:
        props["color_grading"] = color_grading

    # Timeline-level legacy chromakey applies to video clips lacking their own.
    if (isinstance(timeline_chromakey, Mapping) and timeline_chromakey.get("enabled", True)
            and "chroma_key" not in props and str(clip.get("type") or "video") == "video"):
        props["chroma_key"] = {k: deepcopy(v) for k, v in timeline_chromakey.items() if k != "enabled"}

    # Mixer track fields -> clip properties the compiler's amix/volume reads.
    if track is not None:
        if track.get("volume") is not None:
            props["track_volume"] = track["volume"]
        if track.get("pan") is not None:
            props["track_pan"] = track["pan"]
        if track.get("muted") is not None:
            props["track_muted"] = bool(track["muted"])
        if solo_active and not track.get("solo"):
            props["track_solo_excluded"] = True
        else:
            props.pop("track_solo_excluded", None)
    return props


def _normalise_clip(raw: Mapping[str, Any], cursor: float, track_type: str,
                    track: Mapping[str, Any] | None = None, *, solo_active: bool = False,
                    clip_color: Any = None, timeline_chromakey: Any = None) -> dict[str, Any]:
    clip = deepcopy(dict(raw))
    source = deepcopy(clip.get("source") or {})

    storage_key = source.get("storage_key") or clip.get("storage_key")
    media_asset_id = source.get("media_asset_id") or clip.get("media_asset_id")
    if storage_key is not None:
        source["storage_key"] = storage_key
    if media_asset_id is not None:
        source["media_asset_id"] = str(media_asset_id)

    start = _number(
        clip.get("timeline_start", clip.get("start", clip.get("start_time", cursor))),
        cursor,
    )
    raw_duration = clip.get("timeline_duration", clip.get("duration"))
    if raw_duration is None:
        raw_end = _number(clip.get("end", start), start)
        raw_start = _number(clip.get("start", start), start)
        raw_duration = raw_end - raw_start
    duration = _number(raw_duration, 0.0)
    if duration <= 0:
        source_start = _number(clip.get("source_start", 0.0))
        source_end = _number(clip.get("source_end", source_start))
        duration = max(0.0, source_end - source_start)
    if duration <= 0:
        duration = 0.001

    source_start = _number(clip.get("source_start", 0.0))
    source_end = _number(clip.get("source_end", source_start + duration))
    if source_end <= source_start:
        source_end = source_start + duration

    clip["id"] = str(clip.get("id") or f"clip-{int(start * 1000)}")
    clip["type"] = clip.get("type") or track_type
    clip["source"] = source
    clip["source_start"] = source_start
    clip["source_end"] = source_end
    # Canonical: source span only.  Slow motion (timeline longer than the
    # source span) is expressed via properties.speed + timeline_duration;
    # inflating source_duration to the timeline duration broke the
    # compiler's span check and erased the speed ratio.
    clip["source_duration"] = source_end - source_start
    clip["timeline_start"] = start
    clip["timeline_duration"] = duration
    clip["timeline_end"] = start + duration
    clip["sequence_order"] = int(clip.get("sequence_order", 0) or 0)
    clip["properties"] = _canonical_clip_properties(
        clip, track, solo_active=solo_active, clip_color=clip_color,
        timeline_chromakey=timeline_chromakey,
    )
    return clip


def normalize_timeline(timeline_json: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a renderer-ready copy of a timeline.

    This function is intentionally tolerant when reading old project data,
    but always emits the canonical schema.  It never invents source media: a
    clip without a storage key remains visible to the editor and is rejected
    by the render resolver instead of being replaced with fake footage.
    """

    data = deepcopy(dict(timeline_json or {}))
    # Legacy timeline colour preset -> canonical color_settings (never dropped).
    legacy_color_meta = data.pop("color_meta", None)
    if isinstance(legacy_color_meta, Mapping):
        merged_color = dict(legacy_color_meta)
        if isinstance(data.get("color_settings"), Mapping):
            merged_color.update(data["color_settings"])
        data["color_settings"] = merged_color
    clips_color = data.pop("clips_color", None)
    clips_color = clips_color if isinstance(clips_color, Mapping) else {}
    timeline_chromakey = data.pop("chromakey", None)
    raw_tracks = data.get("tracks")
    solo_active = isinstance(raw_tracks, list) and any(
        isinstance(t, Mapping) and t.get("solo") and str(t.get("type") or "audio") == "audio" for t in raw_tracks
    )
    tracks: list[dict[str, Any]] = []

    if isinstance(raw_tracks, list) and raw_tracks:
        for track_index, raw_track in enumerate(raw_tracks):
            if not isinstance(raw_track, Mapping):
                continue
            track_type = str(raw_track.get("type") or "video")
            raw_clips = raw_track.get("clips") or []
            cursor = 0.0
            clips: list[dict[str, Any]] = []
            if isinstance(raw_clips, list):
                for raw_clip in raw_clips:
                    if not isinstance(raw_clip, Mapping):
                        continue
                    clip = _normalise_clip(
                        raw_clip, cursor, track_type, raw_track,
                        solo_active=solo_active,
                        clip_color=clips_color.get(str(raw_clip.get("id"))),
                        timeline_chromakey=timeline_chromakey,
                    )
                    clips.append(clip)
                    cursor = max(cursor, clip["timeline_end"])
            track = deepcopy(dict(raw_track))
            track["id"] = str(track.get("id") or f"{track_type}-{track_index + 1}")
            track["type"] = track_type
            track["track_index"] = int(track.get("track_index", track_index) or track_index)
            track["clips"] = clips
            tracks.append(track)
    else:
        legacy_clips = data.get("clips") or []
        clips: list[dict[str, Any]] = []
        cursor = 0.0
        if isinstance(legacy_clips, list):
            for raw_clip in legacy_clips:
                if not isinstance(raw_clip, Mapping):
                    continue
                clip = _normalise_clip(
                    raw_clip, cursor, "video",
                    clip_color=clips_color.get(str(raw_clip.get("id"))),
                    timeline_chromakey=timeline_chromakey,
                )
                clips.append(clip)
                cursor = max(cursor, clip["timeline_end"])
        tracks.append({"id": "video-1", "type": "video", "track_index": 0, "clips": clips})

    data["tracks"] = tracks
    data.pop("clips", None)
    data["version"] = int(_number(data.get("version", 1), 1.0)) or 1
    data["schema"] = TIMELINE_SCHEMA
    total_duration = max(
        [
            clip["timeline_end"]
            for track in tracks
            for clip in track.get("clips", [])
            if isinstance(clip, Mapping)
        ]
        + [_number(data.get("total_duration", data.get("duration", 0.0)))]
    )
    data["duration"] = total_duration
    data["total_duration"] = total_duration
    return data


def iter_timeline_clips(timeline_json: Mapping[str, Any] | None) -> Iterable[tuple[dict[str, Any], dict[str, Any]]]:
    """Yield ``(track, clip)`` pairs from any supported timeline shape."""

    timeline = normalize_timeline(timeline_json)
    for track in timeline.get("tracks", []):
        for clip in track.get("clips", []):
            yield track, clip


def validate_timeline(timeline_json: Mapping[str, Any] | None) -> list[str]:
    """Validate structural and source-grounding constraints before render."""

    errors: list[str] = []
    timeline = normalize_timeline(timeline_json)
    seen_ids: set[str] = set()
    for track, clip in iter_timeline_clips(timeline):
        clip_id = str(clip.get("id"))
        if clip_id in seen_ids:
            errors.append(f"duplicate clip id: {clip_id}")
        seen_ids.add(clip_id)
        if clip["timeline_end"] <= clip["timeline_start"]:
            errors.append(f"clip {clip_id} has non-positive timeline duration")
        if clip["source_end"] <= clip["source_start"]:
            errors.append(f"clip {clip_id} has invalid source range")
        if track.get("type") in {"video", "audio"} and not clip.get("source", {}).get("storage_key"):
            errors.append(f"clip {clip_id} has no source storage key")
    return errors
