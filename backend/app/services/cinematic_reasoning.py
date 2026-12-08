"""AI Cinematic Reasoning Service (Phase 19): Narrative arc, jump-cut guard, J/L audio bridges."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List

from app.core.timeline import normalize_timeline


class CinematicReasoningEngine:
    """Applies formal film-editing grammar checks and improvements to a canonical timeline."""

    def analyze_timeline(self, timeline_json: Dict[str, Any] | None) -> Dict[str, Any]:
        canonical = normalize_timeline(timeline_json)
        video_clips = [
            c
            for t in canonical.get("tracks", [])
            if str(t.get("type", "")).lower() == "video"
            for c in t.get("clips", [])
        ]
        video_clips.sort(key=lambda c: float(c.get("timeline_start", 0.0)))
        audio_clips = [
            c
            for t in canonical.get("tracks", [])
            if str(t.get("type", "")).lower() == "audio"
            for c in t.get("clips", [])
        ]

        total_dur = max(0.001, float(canonical.get("total_duration", 0.0) or 0.0))
        jump_cut_warnings: List[Dict[str, Any]] = []
        audio_bridge_opportunities: List[Dict[str, Any]] = []
        suggestions: List[str] = []

        # 1. Narrative / Pacing Arc breakdown (Setup / Rising / Climax / Resolution)
        arc_buckets: Dict[str, List[float]] = {
            "setup": [],
            "rising": [],
            "climax": [],
            "resolution": [],
        }
        for clip in video_clips:
            mid = (float(clip.get("timeline_start", 0.0)) + float(clip.get("timeline_end", 0.0))) / 2.0
            pos = mid / total_dur
            dur = float(clip.get("timeline_duration", 0.0))
            if pos < 0.25:
                arc_buckets["setup"].append(dur)
            elif pos < 0.6:
                arc_buckets["rising"].append(dur)
            elif pos < 0.85:
                arc_buckets["climax"].append(dur)
            else:
                arc_buckets["resolution"].append(dur)

        def _avg(vals: List[float]) -> float:
            return round(sum(vals) / len(vals), 2) if vals else 0.0

        arc_summary = {
            phase: {"clip_count": len(vals), "avg_shot_duration": _avg(vals)}
            for phase, vals in arc_buckets.items()
        }

        # 2. 30-degree / consecutive same-source jump-cut detector
        for i in range(len(video_clips) - 1):
            a = video_clips[i]
            b = video_clips[i + 1]
            src_a = (a.get("source") or {}).get("media_asset_id") or (a.get("source") or {}).get("storage_key")
            src_b = (b.get("source") or {}).get("media_asset_id") or (b.get("source") or {}).get("storage_key")
            gap_src = abs(float(b.get("source_start", 0.0)) - float(a.get("source_end", 0.0)))
            scale_a = (a.get("properties") or {}).get("shot_scale")
            scale_b = (b.get("properties") or {}).get("shot_scale")

            if src_a and src_a == src_b and 0.01 < gap_src < 2.0 and scale_a == scale_b:
                jump_cut_warnings.append(
                    {
                        "timestamp": round(float(b.get("timeline_start", 0.0)), 3),
                        "clip_ids": [a.get("id"), b.get("id")],
                        "reason": "Consecutive clips from same source with small time jump and identical framing scale.",
                        "recommended_fix": "Insert B-roll cutaway or punch-in scale (1.2x) on second clip.",
                    }
                )

            # Suggest J/L-cut bridge between multi-second speech/video cuts
            if float(a.get("timeline_duration", 0.0)) >= 2.0 and float(b.get("timeline_duration", 0.0)) >= 2.0:
                audio_bridge_opportunities.append(
                    {
                        "cut_at": round(float(b.get("timeline_start", 0.0)), 3),
                        "bridge_type": "J-cut" if i % 2 == 0 else "L-cut",
                        "overlap_seconds": 0.4,
                    }
                )

        if jump_cut_warnings:
            suggestions.append(
                f"Detected {len(jump_cut_warnings)} potential jump-cut(s); apply 1.2x punch-in or B-roll cutaway."
            )
        if arc_buckets["climax"] and arc_buckets["setup"]:
            if _avg(arc_buckets["climax"]) > _avg(arc_buckets["setup"]) + 0.5:
                suggestions.append(
                    "Climax cuts are slower than setup shots; tighten climax clip durations for stronger dramatic momentum."
                )
        if len(video_clips) >= 2 and not audio_clips:
            suggestions.append("No dedicated BGM/dialogue bridge audio track found; consider adding ambient music bed.")
        if not suggestions:
            suggestions.append("Cinematic shot progression, scale variety, and pacing arc are cohesive.")

        if not video_clips:
            score = 0.0
        else:
            # Objective rubric from 0.0: arc diversity (up to 35) + shot-scale variety (up to 30) + audio bed presence (up to 25) + pacing balance (10)
            populated_phases = sum(1 for vals in arc_buckets.values() if vals)
            score = min(35.0, populated_phases * 8.75)

            scales = {
                (c.get("properties") or {}).get("shot_scale")
                for c in video_clips
                if (c.get("properties") or {}).get("shot_scale")
            }
            if len(scales) >= 3:
                score += 30.0
            elif len(scales) == 2:
                score += 20.0
            elif len(video_clips) == 1 or len(scales) == 1:
                score += 10.0

            if audio_clips:
                score += 25.0
            elif audio_bridge_opportunities:
                score += 10.0

            if not (arc_buckets["climax"] and arc_buckets["setup"] and _avg(arc_buckets["climax"]) > _avg(arc_buckets["setup"]) + 0.5):
                score += 10.0

            score -= min(40.0, 15.0 * len(jump_cut_warnings))

        return {
            "score": round(max(0.0, min(100.0, score)), 1),
            "clip_count": len(video_clips),
            "arc_analysis": arc_summary,
            "jump_cut_warnings": jump_cut_warnings,
            "audio_bridge_opportunities": audio_bridge_opportunities[:6],
            "suggestions": suggestions,
        }

    def apply_reasoning_fixes(self, timeline_json: Dict[str, Any] | None) -> Dict[str, Any]:
        """Apply jump-cut scale alternation and J/L-cut metadata hints to canonical timeline."""
        updated = deepcopy(normalize_timeline(timeline_json))
        report = self.analyze_timeline(updated)
        warn_clip_ids = {
            w["clip_ids"][1]
            for w in report["jump_cut_warnings"]
            if len(w.get("clip_ids", [])) > 1
        }
        scale_cycle = ["Wide Shot", "Medium Shot", "Close-Up"]

        for track in updated.get("tracks", []):
            if str(track.get("type", "")).lower() != "video":
                continue
            for idx, clip in enumerate(track.get("clips", [])):
                props = dict(clip.get("properties") or {})
                props.setdefault("shot_scale", scale_cycle[idx % len(scale_cycle)])
                if clip.get("id") in warn_clip_ids:
                    props["scale"] = round(max(float(props.get("scale", 1.0)), 1.2), 2)
                    props["cinematic_fix"] = "punch_in_jump_cut_avoidance"
                if idx > 0 and float(clip.get("timeline_duration", 0.0)) >= 2.0:
                    props.setdefault("audio_lead_in_sec", 0.4)
                clip["properties"] = props

        meta = dict(updated.get("metadata") or {})
        meta["cinematic_review"] = {
            "score": report["score"],
            "jump_cuts_mitigated": len(warn_clip_ids),
        }
        updated["metadata"] = meta
        return updated


_cinematic_engine = CinematicReasoningEngine()


def get_cinematic_reasoning_engine() -> CinematicReasoningEngine:
    return _cinematic_engine
