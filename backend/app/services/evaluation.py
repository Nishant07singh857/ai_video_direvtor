"""Deterministic AI Evaluation & Benchmark Regression Suite (Phase 42)."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

from app.core.timeline import normalize_timeline, validate_timeline


class AIEvaluator:
    """Evaluate structural quality and run regression benchmarks on timelines."""

    def evaluate_timeline(self, timeline_json: Mapping[str, Any] | None) -> dict[str, Any]:
        timeline = normalize_timeline(timeline_json)
        errors = list(validate_timeline(timeline))
        clips = [clip for track in timeline["tracks"] for clip in track.get("clips", [])]
        if not clips:
            errors.append("timeline has no clips")
        duration = float(timeline.get("total_duration", 0.0) or 0.0)
        covered = sum(float(clip.get("timeline_duration", 0.0) or 0.0) for clip in clips)
        flash_frames = [
            clip.get("id")
            for clip in clips
            if 0.0 < float(clip.get("timeline_duration", 0.0) or 0.0) < 0.4
        ]
        score = 100.0
        if errors:
            score -= min(60.0, 20.0 * len(errors))
        if flash_frames:
            score -= min(25.0, 5.0 * len(flash_frames))
        if duration > 0 and covered == 0:
            score -= 30.0
        return {
            "valid": not errors and not flash_frames,
            "errors": errors,
            "flash_frame_clip_ids": flash_frames,
            "clip_count": len(clips),
            "duration": duration,
            "covered_duration": covered,
            "coverage_ratio": round(covered / duration, 4) if duration else 0.0,
            "quality_score": round(max(0.0, score), 1),
        }

    def run_regression_suite(
        self, scenarios: List[Dict[str, Any]] | None = None
    ) -> Dict[str, Any]:
        """Run evaluation across golden canonical scenarios or supplied test timelines."""
        suite = scenarios if scenarios is not None else [
            {
                "name": "balanced_dialogue_cut",
                "timeline": {
                    "tracks": [
                        {
                            "id": "v1",
                            "type": "video",
                            "clips": [
                                {"id": "c1", "source": {"storage_key": "a.mp4"}, "source_start": 0, "source_end": 3, "timeline_start": 0, "timeline_duration": 3},
                                {"id": "c2", "source": {"storage_key": "b.mp4"}, "source_start": 0, "source_end": 4, "timeline_start": 3, "timeline_duration": 4},
                            ],
                        }
                    ],
                    "total_duration": 7.0,
                },
                "expect_valid": True,
            },
            {
                "name": "empty_timeline_guard",
                "timeline": {"tracks": [], "total_duration": 0.0},
                "expect_valid": False,
            },
            {
                "name": "flash_frame_guard",
                "timeline": {
                    "tracks": [
                        {
                            "id": "v1",
                            "type": "video",
                            "clips": [
                                {"id": "c-flash", "source": {"storage_key": "a.mp4"}, "source_start": 0, "source_end": 0.15, "timeline_start": 0, "timeline_duration": 0.15},
                            ],
                        }
                    ],
                    "total_duration": 0.15,
                },
                "expect_valid": False,
            },
            {
                "name": "missing_source_key_guard",
                "timeline": {
                    "tracks": [
                        {
                            "id": "v1",
                            "type": "video",
                            "clips": [
                                {"id": "c-nosrc", "source": {}, "source_start": 0, "source_end": 2.0, "timeline_start": 0, "timeline_duration": 2.0},
                            ],
                        }
                    ],
                    "total_duration": 2.0,
                },
                "expect_valid": False,
            },
        ]

        results: List[Dict[str, Any]] = []
        passed = 0
        for item in suite:
            ev = self.evaluate_timeline(item.get("timeline"))
            expected = item.get("expect_valid")
            ok = True if expected is None else (ev["valid"] == bool(expected))
            if ok:
                passed += 1
            results.append(
                {
                    "name": item.get("name", "unnamed"),
                    "passed": ok,
                    "expect_valid": expected,
                    "evaluation": ev,
                }
            )

        total = len(results)
        return {
            "total": total,
            "passed": passed,
            "pass_rate": round(passed / total, 4) if total else 1.0,
            "results": results,
        }


def get_ai_evaluator() -> AIEvaluator:
    return AIEvaluator()
