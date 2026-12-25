"""Gap 1 unit/API proofs: legacy lift, mixer compiler chain, freeze, undo,
audio mixer execution + peak/RMS, single-source presets."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.timeline import normalize_timeline

FFMPEG = shutil.which(settings.FFMPEG_PATH or "ffmpeg")
API = settings.API_V1_PREFIX


def test_legacy_top_level_settings_lift_into_properties():
    legacy = {
        "color_meta": {"brightness": 0.1, "active_preset": "golden_hour"},
        "clips_color": {"c1": {"saturation": 1.4}},
        "chromakey": {"enabled": True, "color": "#00FF00", "similarity": 0.3, "blend": 0.1},
        "audio_settings": {"master_volume": 0.5},
        "tracks": [
            {"id": "v1", "type": "video", "track_index": 0, "clips": [{
                "id": "c1", "type": "video",
                "source": {"storage_key": "k.mp4"},
                "source_start": 0, "source_end": 2, "timeline_start": 0,
                "timeline_duration": 2,
                "effects": [{"id": "e1", "type": "blur", "intensity": 4}],
                "blend_mode": "multiply", "opacity": 0.5,
                "color_meta": {"contrast": 1.2},
                "properties": {"effects": [{"id": "e2", "type": "vignette", "intensity": 0.5}]},
            }]},
            {"id": "a1", "type": "audio", "track_index": 1, "volume": 0.25,
             "pan": -0.5, "muted": False, "solo": True, "clips": [{
                 "id": "c2", "type": "audio", "source": {"storage_key": "k.mp4"},
                 "source_start": 0, "source_end": 2, "timeline_start": 0,
                 "timeline_duration": 2, "volume": 0.8, "properties": {},
             }]},
            {"id": "a2", "type": "audio", "track_index": 2, "volume": 1.0, "clips": [{
                "id": "c3", "type": "audio", "source": {"storage_key": "k.mp4"},
                "source_start": 0, "source_end": 2, "timeline_start": 0,
                "timeline_duration": 2, "properties": {},
            }]},
        ],
    }
    out = normalize_timeline(legacy)
    assert out["color_settings"]["active_preset"] == "golden_hour"
    assert "color_meta" not in out and "clips_color" not in out and "chromakey" not in out
    props = out["tracks"][0]["clips"][0]["properties"]
    assert {e["id"] for e in props["effects"]} == {"e1", "e2"}  # merged, none dropped
    assert props["blend_mode"] == "multiply" and props["opacity"] == 0.5
    assert props["color_grading"] == {"contrast": 1.2, "saturation": 1.4}
    assert props["chroma_key"]["color"] == "#00FF00"
    assert "effects" not in out["tracks"][0]["clips"][0]
    audio_props = out["tracks"][1]["clips"][0]["properties"]
    assert audio_props["volume"] == 0.8
    assert audio_props["track_volume"] == 0.25 and audio_props["track_pan"] == -0.5
    # Solo on a1 excludes a2's clip.
    assert out["tracks"][2]["clips"][0]["properties"]["track_solo_excluded"] is True
    # Idempotent.
    assert normalize_timeline(out) == out


def test_compiler_mixer_chain_volume_pan_eq_fade_master():
    from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip, TimelineCompiler

    clip = ResolvedClip(
        clip_id="a1", track_type="audio", source_path="in.mp4",
        source_start=0, source_end=2, source_duration=2,
        timeline_start=0, timeline_end=2, timeline_duration=2, sequence_order=0,
        properties={"volume": 0.8, "track_volume": 0.25, "pan": 1.0,
                    "eq": {"bass": 6}, "fade_in": 0.5},
        track_index=1,
    )
    result = TimelineCompiler().compile(
        {"total_duration": 2, "audio_settings": {"master_volume": 0.5}},
        [clip], {"width": 160, "height": 90, "fps": 24},
    )
    graph = result.ffmpeg_inputs.filter_complex
    assert "volume=0.1" in graph  # 0.8 x 0.25 x 0.5
    assert "pan=stereo|c0=0*c0|c1=1*c1" in graph
    assert "equalizer=f=100" in graph and "afade=t=in" in graph


def test_presets_single_source_of_truth():
    from video_engine.rendering.export import CANONICAL_EXPORT_PRESETS, EXPORT_PRESETS as VE_PRESETS
    from app.services.render_presets import DEFAULT_PRESETS, EXPORT_PRESETS

    assert VE_PRESETS is CANONICAL_EXPORT_PRESETS
    for preset in CANONICAL_EXPORT_PRESETS:
        derived = EXPORT_PRESETS[preset.key]
        assert derived["width"] == preset.width and derived["crf"] == preset.crf
        assert derived["audio_bitrate"] == preset.audio_bitrate
    canonical_names = {p.name for p in CANONICAL_EXPORT_PRESETS}
    assert {d["name"] for d in DEFAULT_PRESETS} <= canonical_names
    assert EXPORT_PRESETS["youtube_1080p"]["width"] == 1920
    assert EXPORT_PRESETS["podcast_audio"]["audio_only"] is True


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")
async def test_freeze_keeps_after_portion_and_adds_duration(tmp_path: Path):
    from app.services.speed_ramp_service import SpeedRampService

    source = tmp_path / "in.mp4"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                    "-i", "testsrc2=size=160x90:rate=25", "-t", "2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)], check=True)
    svc = SpeedRampService()
    assert "concat=n=3" in svc.build_freeze_filter(0.5, 1.0)
    out = tmp_path / "frozen.mp4"
    await svc.apply_freeze_to_clip(str(source), str(out), 0.5, 1.0)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(out)], check=True, capture_output=True, text=True)
    assert float(probe.stdout.strip()) == pytest.approx(3.0, abs=0.15)

    def frame(t: float) -> bytes:
        return subprocess.run(
            [FFMPEG, "-v", "error", "-ss", str(t), "-i", str(out),
             "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
            check=True, capture_output=True).stdout

    frozen, after = frame(0.75), frame(2.5)
    assert frozen and after
    mean_diff = sum(abs(a - b) for a, b in zip(frozen, after)) / len(frozen)
    assert mean_diff > 2  # post-freeze footage exists and differs


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")
async def test_audio_mixer_service_real_mix_and_levels(tmp_path: Path):
    from app.services.audio_mixer_service import AudioMixerService

    tone = tmp_path / "tone.wav"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                    "-i", "sine=frequency=440:sample_rate=48000", "-t", "1",
                    str(tone)], check=True)
    svc = AudioMixerService()
    stats = await svc.get_audio_stats(str(tone))
    assert stats["peak_db"] > stats["rms_db"] > -60
    assert 0 < stats["rms_linear"] <= stats["peak_linear"] <= 1.0

    loud = await svc.mix_tracks([{"path": str(tone), "volume": 1.0}],
                                str(tmp_path / "loud.m4a"), master_volume=1.0)
    quiet = await svc.mix_tracks([{"path": str(tone), "volume": 0.25}],
                                 str(tmp_path / "quiet.m4a"), master_volume=0.5)
    # 0.125 gain = -18 dB.
    assert quiet["rms_db"] < loud["rms_db"] - 12
    soloed = await svc.mix_tracks(
        [{"path": str(tone), "volume": 1.0, "solo": True},
         {"path": str(tone), "volume": 1.0}],
        str(tmp_path / "solo.m4a"))
    assert soloed["rms_db"] == pytest.approx(loud["rms_db"], abs=2)


async def _timeline_with_clip(client, auth_headers, test_project):
    created = await client.post(
        f"{API}/projects/{test_project.id}/timelines",
        json={"name": "Undo"}, headers=auth_headers)
    assert created.status_code == 201, created.text
    timeline_id = created.json()["id"]
    patched = await client.patch(
        f"{API}/projects/{test_project.id}/timelines/{timeline_id}",
        json={"tracks": [{"id": "v1", "type": "video", "track_index": 0, "clips": [{
            "id": "c1", "type": "video", "source": {"storage_key": "k.mp4"},
            "source_start": 0, "source_end": 4, "source_duration": 4,
            "timeline_start": 0, "timeline_duration": 4, "timeline_end": 4,
            "sequence_order": 0, "properties": {},
        }]}]},
        headers=auth_headers)
    assert patched.status_code == 200, patched.text
    return timeline_id


async def test_undo_snapshot_missing_errors_visibly(
    client, db_session, auth_headers, test_project,
):
    from app.models.editing import EditOperation, EditOperationType

    timeline_id = await _timeline_with_clip(client, auth_headers, test_project)
    # Legacy edit row without a snapshot, newest sequence.
    from uuid import UUID
    db_session.add(EditOperation(
        project_id=test_project.id, timeline_id=UUID(timeline_id),
        target_item_id="c1", operation_type=EditOperationType.TRIM,
        parameters={"trim_end": 2.0}, sequence_order=999,
    ))
    await db_session.commit()
    undo = await client.post(
        f"{API}/projects/{test_project.id}/timelines/{timeline_id}/undo",
        headers=auth_headers)
    assert undo.status_code == 409, undo.text
    assert "no undo snapshot" in undo.json()["detail"]


async def test_clip_patch_and_advanced_trim_enter_undo(
    client, auth_headers, test_project,
):
    timeline_id = await _timeline_with_clip(client, auth_headers, test_project)
    base = f"{API}/projects/{test_project.id}/timelines/{timeline_id}"

    patch = await client.patch(f"{base}/clips/c1", json={"volume": 0.3},
                               headers=auth_headers)
    assert patch.status_code == 200, patch.text
    # Top-level volume patch canonicalised into properties.
    assert patch.json()["clip"]["properties"]["volume"] == pytest.approx(0.3)
    undo = await client.post(f"{base}/undo", headers=auth_headers)
    assert undo.status_code == 200, undo.text
    clip = undo.json()["timeline"]["tracks"][0]["clips"][0]
    assert "volume" not in clip.get("properties", {})

    trim = await client.post(
        f"{base}/trim-advanced",
        json={"mode": "ripple_trim", "clip_id": "c1", "delta_seconds": -1.0, "edge": "end"},
        headers=auth_headers)
    assert trim.status_code == 200, trim.text
    assert trim.json()["timeline_json"]["total_duration"] == pytest.approx(3.0)
    undo = await client.post(f"{base}/undo", headers=auth_headers)
    assert undo.status_code == 200, undo.text
    assert undo.json()["timeline"]["total_duration"] == pytest.approx(4.0)


def test_compiler_pip_scale_position_stabilize_rotation():
    from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip, TimelineCompiler

    base = ResolvedClip(
        clip_id="main", track_type="video", source_path="in.mp4",
        source_start=0, source_end=2, source_duration=2,
        timeline_start=0, timeline_end=2, timeline_duration=2, sequence_order=0,
        properties={}, track_index=0)
    pip = ResolvedClip(
        clip_id="pip", track_type="video", source_path="in.mp4",
        source_start=0, source_end=2, source_duration=2,
        timeline_start=0, timeline_end=2, timeline_duration=2, sequence_order=0,
        properties={"pip_parent": "main", "position_x": 0.35, "position_y": -0.35,
                    "scale_x": 0.3, "scale_y": 0.3, "rotation": 10,
                    "effects": [{"type": "stabilize", "intensity": 1.0}]},
        track_index=1)
    result = TimelineCompiler().compile(
        {"total_duration": 2}, [base, pip], {"width": 160, "height": 90, "fps": 24})
    graph = result.ffmpeg_inputs.filter_complex
    assert "scale=48:26" in graph  # 0.3 of 160x90, even dimensions
    assert "x='(W-w)/2+0.35*W'" in graph and "y='(H-h)/2+-0.35*H'" in graph
    assert "deshake" in graph
    assert "rotate=10*PI/180" in graph


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")
async def test_batch_export_service_real_file(tmp_path: Path):
    from app.services.batch_export_service import BatchExportService
    from app.services.export_presets_service import PRESET_FFMPEG_ARGS, get_ffmpeg_args_for_preset
    from app.services.render_presets import EXPORT_PRESETS

    # Every canonical preset key round-trips to real FFmpeg args.
    assert set(PRESET_FFMPEG_ARGS) == set(EXPORT_PRESETS)
    for key in EXPORT_PRESETS:
        assert get_ffmpeg_args_for_preset(key)

    source = tmp_path / "in.mp4"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                    "-i", "color=c=red:size=160x90:rate=24",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                    "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(source)], check=True)
    results = await BatchExportService().batch_export(
        str(source), str(tmp_path / "out"), ["twitter", "podcast_audio"], "clip")
    assert all(r["success"] for r in results), results
    for r in results:
        assert Path(r["output_path"]).stat().st_size > 0


def test_compiler_blurred_fill_and_text_wrap_no_black_bars():
    from video_engine.rendering.timeline_to_ffmpeg import (
        ResolvedClip, TimelineCompiler, wrap_text_for_frame)

    clip = ResolvedClip(
        clip_id="c1", track_type="video", source_path="in.mp4",
        source_start=0, source_end=2, source_duration=2,
        timeline_start=0, timeline_end=2, timeline_duration=2,
        sequence_order=0, properties={}, track_index=0)
    result = TimelineCompiler().compile(
        {"total_duration": 2,
         "graphics_layers": [{
             "layer_type": "text",
             "content": "STEM Coaching - Admission Open Demo Offer",
             "start_time": 0, "duration": 2, "font_size": 72,
             "position_x": 0.5, "position_y": 0.16}]},
        [clip], {"width": 1080, "height": 1920, "fps": 30})
    graph = result.ffmpeg_inputs.filter_complex
    assert "gblur=sigma=12" in graph  # blurred fill, black bars nahi
    assert "expansion=none" in graph  # 50% OFF jaisa text render na giraye
    assert "pad=1080:1920" not in graph
    # Lamba title wrap hota hai, ek line me kata nahi jaata.
    assert graph.count("drawtext=") >= 2
    # xfade chain exact-end truncate na ho: clone-pad hona chahiye.
    clip2 = ResolvedClip(
        clip_id="c2", track_type="video", source_path="in2.mp4",
        source_start=0, source_end=2, source_duration=2,
        timeline_start=1.967, timeline_end=3.967, timeline_duration=2,
        sequence_order=1, properties={}, track_index=0)
    clip.properties = {"transition": {"type": "hard_cut", "duration": 0.033}}
    graph2 = TimelineCompiler().compile(
        {"total_duration": 3.967}, [clip, clip2],
        {"width": 1080, "height": 1920, "fps": 30}
    ).ffmpeg_inputs.filter_complex
    assert "tpad=stop_mode=clone" in graph2
    lines, fitted = wrap_text_for_frame(
        "STEM Coaching - Admission Open Demo Offer", 1080, 72)
    assert len(lines) >= 2 and fitted <= 72
    assert all(len(line) * 0.58 * fitted <= 1080 for line in lines)
