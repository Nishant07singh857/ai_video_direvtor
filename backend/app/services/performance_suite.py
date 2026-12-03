"""Performance & Scalability Benchmark Suite (Phase 43)."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from PIL import Image

from app.core.timeline import normalize_timeline, validate_timeline
from app.services.video_intelligence import VideoIntelligenceService
from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip, TimelineCompiler


def _build_synthetic_timeline(clip_count: int) -> tuple[Dict[str, Any], List[ResolvedClip]]:
    clips_json = []
    resolved = []
    cursor = 0.0
    for idx in range(clip_count):
        dur = 1.5
        cid = f"clip-{idx}"
        clips_json.append(
            {
                "id": cid,
                "source": {
                    "media_asset_id": "00000000-0000-0000-0000-000000000001",
                    "storage_key": "media/bench.mp4",
                },
                "source_start": 0.0,
                "source_end": dur,
                "timeline_start": cursor,
                "timeline_end": cursor + dur,
                "sequence_order": idx,
                "properties": {"volume": 1.0, "speed": 1.0},
            }
        )
        resolved.append(
            ResolvedClip(
                clip_id=cid,
                track_type="video",
                source_path="/tmp/bench.mp4",
                source_start=0.0,
                source_end=dur,
                source_duration=dur,
                timeline_start=cursor,
                timeline_end=cursor + dur,
                timeline_duration=dur,
                sequence_order=idx,
                properties={"volume": 1.0, "speed": 1.0},
                track_index=0,
            )
        )
        cursor += dur

    timeline = {
        "total_duration": cursor,
        "tracks": [{"id": "v1", "type": "video", "track_index": 0, "clips": clips_json}],
    }
    return timeline, resolved


def run_performance_benchmark() -> Dict[str, Any]:
    """Benchmark timeline validation/compilation across small/medium/250-clip projects + visual AI throughput."""
    compiler = TimelineCompiler()
    output_cfg = {"width": 1280, "height": 720, "fps": 30, "video_codec": "libx264", "crf": 23}
    tiers = []
    slos = {"small": 150.0, "medium": 350.0, "large": 1200.0}

    for label, count in (("small", 5), ("medium", 50), ("large", 250)):
        raw_tl, resolved = _build_synthetic_timeline(count)
        t0 = time.perf_counter()
        canon = normalize_timeline(raw_tl)
        errors = validate_timeline(canon)
        t_val = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        compiled = compiler.compile(canon, resolved, output_cfg)
        t_comp = (time.perf_counter() - t1) * 1000.0

        total_ms = round(t_val + t_comp, 2)
        tiers.append(
            {
                "tier": label,
                "clip_count": count,
                "validation_errors": len(errors),
                "validate_ms": round(t_val, 2),
                "compile_ms": round(t_comp, 2),
                "total_ms": total_ms,
                "slo_budget_ms": slos[label],
                "slo_passed": len(errors) == 0 and total_ms <= slos[label] and bool(compiled.ffmpeg_inputs.filter_complex),
            }
        )

    # Benchmark VideoIntelligence frame embedding extraction
    import tempfile
    from pathlib import Path

    vi = VideoIntelligenceService()
    with tempfile.TemporaryDirectory(prefix="bench-frame-") as tmpdir:
        frame_path = Path(tmpdir) / "frame.jpg"
        Image.new("RGB", (160, 90), color=(90, 140, 210)).save(frame_path, format="JPEG")
        loops = 10
        te0 = time.perf_counter()
        for _ in range(loops):
            vi.compute_frame_embedding(str(frame_path))
        embed_sec = max(time.perf_counter() - te0, 1e-6)
    embed_fps = round(loops / embed_sec, 1)

    large_tier = tiers[-1]
    bottleneck = "compile" if large_tier["compile_ms"] >= large_tier["validate_ms"] else "validate"

    return {
        "tiers": tiers,
        "embedding_throughput_fps": embed_fps,
        "largest_project_bottleneck": bottleneck,
        "slos_passed": all(t["slo_passed"] for t in tiers),
    }
