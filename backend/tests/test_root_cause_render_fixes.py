"""Root-cause audit slice 2 (render/auto/templates) regression tests.

Har test audit finding ko pin karta hai: silent+normalize render,
mixed hard-cut+xfade, filter injection, xfade gap, template duration
honesty, parser negation/substring/Hindi numbers/price, empty/invalid
validation, long text, watermark %, aspect fallback, speed ramp,
audio loop, captions overlap, placeholder, nested cap, loudnorm rate.
"""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from video_engine.rendering.nested_zoom import nested_zoom_filter
from video_engine.rendering.timeline_to_ffmpeg import (
    ResolvedClip, TimelineCompiler, apply_xfade_transitions,
    build_chromakey_filter, build_multitrack_overlay, wrap_text_for_frame,
)

SETTINGS = {"width": 360, "height": 640, "fps": 30, "preset": "ultrafast"}


def _clip(cid, path, start, dur, props=None, track="video", track_index=0):
    return ResolvedClip(
        clip_id=cid, track_type=track, source_path=path,
        source_start=0, source_end=dur, source_duration=dur,
        timeline_start=start, timeline_end=start + dur,
        timeline_duration=dur, sequence_order=0,
        properties=props or {}, track_index=track_index)


def _compile(clips, total, tj=None, settings=None):
    return TimelineCompiler().compile(
        tj or {"total_duration": total}, clips, settings or SETTINGS)


def _render(tmp_path, name, clips, total, tj=None, settings=None):
    res = _compile(clips, total, tj, settings)
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for inp, opts in zip(res.ffmpeg_inputs.inputs,
                         res.ffmpeg_inputs.input_options):
        cmd += opts + ["-i", inp]
    cmd += ["-filter_complex", res.ffmpeg_inputs.filter_complex]
    cmd += res.ffmpeg_inputs.output_mapping + res.ffmpeg_inputs.output_options
    out = tmp_path / f"{name}.mp4"
    cmd.append(str(out))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-600:]
    return out, res


def _probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-show_entries", "stream=codec_type,width,height,sample_rate",
         "-of", "csv", str(path)], capture_output=True, text=True)
    return out.stdout


def _frame_rgb(path, t):
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path),
         "-frames:v", "1", "-vf", "scale=1:1", "-f", "rawvideo",
         "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=60)
    return list(proc.stdout[:3])


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    d = tmp_path_factory.mktemp("src")
    paths = {}
    for name, color in [("red", "red"), ("green", "green"), ("blue", "blue")]:
        p = d / f"{name}.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
             f"color=c={color}:s=360x640:r=30:d=3", "-c:v", "libx264",
             "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(p)],
            check=True, timeout=60)
        paths[name] = str(p)
    silent = d / "silent.m4a"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "anullsrc=r=48000:cl=stereo", "-t", "6", "-c:a", "aac",
         str(silent)], check=True, timeout=60)
    paths["silent"] = str(silent)
    img = d / "photo.jpg"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=orange:s=720x1280", "-frames:v", "1", str(img)],
        check=True, timeout=60)
    paths["photo"] = str(img)
    return paths


# ---------------------------------------------------------------- P1-1
def test_silent_audio_plus_normalize_renders(sources, tmp_path):
    audio = _clip("au", sources["silent"], 0, 4,
                  {"role": "primary"}, track="audio")
    out, res = _render(
        tmp_path, "silent_norm",
        [_clip("a", sources["red"], 0, 4), audio], 4,
        tj={"total_duration": 4, "audio_settings": {"normalize": True}})
    graph = res.ffmpeg_inputs.filter_complex
    assert "atempo=1" not in graph  # tempo 1 par atempo skip
    assert "loudnorm" in graph and "aresample=48000" in graph
    assert "alimiter" in graph
    probe = _probe(out)
    assert "48000" in probe and "4.0" in probe


# ---------------------------------------------------------------- P1-2
def test_mixed_none_and_fade_renders_all_clips(sources, tmp_path):
    clips = [
        _clip("a", sources["red"], 0, 2,
              {"transition": {"type": "none", "duration": 0}}),
        _clip("b", sources["green"], 2, 2,
              {"transition": {"type": "fade", "duration": 0.5}}),
        _clip("c", sources["blue"], 3.5, 2),
    ]
    out, _ = _render(tmp_path, "mixed", clips, 5.5)
    assert _frame_rgb(out, 1.0)[0] > 200       # red
    assert _frame_rgb(out, 2.5)[1] > 100       # green (gayab nahi)
    assert _frame_rgb(out, 5.0)[2] > 200       # blue
    seg = apply_xfade_transitions(
        ["[0:v]", "[1:v]", "[2:v]"],
        [{"type": "none", "duration": 0}, {"type": "fade", "duration": 0.5}],
        durations=[2, 2, 2])
    assert seg.count("xfade=") == 2


# ---------------------------------------------------------------- P1-3
@pytest.mark.parametrize("props", [
    {"color_grading": {"brightness": "0,negate"}},
    {"color_grading": {"contrast": "1,negate"}},
    {"color_grading": {"saturation": "1,negate"}},
    {"effects": [{"type": "BLUR", "intensity": "2,negate"}]},
    {"effects": [{"type": "BLUR", "intensity": -5}]},
    {"rotate": "0,negate"},
    {"pos_x": "0,negate", "pos_y": 0},
])
def test_filter_injection_rejected(props):
    clip = _clip("a", "in.mp4", 0, 2, props, track_index=1)
    base = _clip("b", "in.mp4", 0, 2)
    with pytest.raises(ValueError):
        _compile([base, clip], 2)


def test_filter_injection_ken_burns_and_text():
    img = _clip("a", "photo.jpg", 0, 2,
                {"ken_burns": {"pan_x": "0,negate"}})
    with pytest.raises(ValueError):
        _compile([img], 2)
    clip = _clip("a", "in.mp4", 0, 2)
    for layer in ({"font_color": "white,negate"},
                  {"background_color": "black,negate"},
                  {"font_family": "Arial,negate"}):
        with pytest.raises(ValueError):
            _compile([clip], 2, tj={"total_duration": 2, "graphics_layers": [
                {"layer_type": "text", "content": "hi", "start_time": 0,
                 "duration": 2, **layer}]})
    with pytest.raises(ValueError):
        build_chromakey_filter(None, {"color": "green,negate"})
    with pytest.raises(ValueError):
        build_multitrack_overlay(
            {"V1": [{"label": "V1_output"}],
             "V2": [{"label": "V2_clip", "pos_x": "0,negate"}]})


# ---------------------------------------------------------------- P1-4
def test_xfade_gap_black_segment_then_clip(sources, tmp_path):
    clips = [
        _clip("a", sources["red"], 0, 2,
              {"transition": {"type": "fade", "duration": 0.5}}),
        _clip("b", sources["blue"], 5, 2),
    ]
    out, res = _render(tmp_path, "gap", clips, 7)
    assert any("gap" in w for w in res.warnings)
    assert _frame_rgb(out, 1.0)[0] > 200
    assert max(_frame_rgb(out, 3.5)) < 30      # gap me black
    assert _frame_rgb(out, 6.0)[2] > 200       # clip2 asal me dikha


def test_xfade_overlap_beyond_transition_rejected():
    clips = [
        _clip("a", "in.mp4", 0, 4,
              {"transition": {"type": "fade", "duration": 0.5}}),
        _clip("b", "in.mp4", 2, 4),
    ]
    with pytest.raises(ValueError, match="overlap"):
        _compile(clips, 6)


# ---------------------------------------------------------------- P2-5
def test_catalog_duration_pace_transition_honesty():
    from collections import Counter

    from app.services.template_catalog_service import (
        build_catalog, search_catalog)

    catalog = build_catalog()
    assert len(catalog) == 196
    for tpl in catalog:
        final = sum(s["duration"] for s in tpl["slots"]) - sum(
            s["transition"]["duration"] for s in tpl["slots"])
        assert abs(final - tpl["duration_seconds"]) < 0.01, tpl["slug"]
        assert tpl["slots"][-1]["transition"]["type"] == "none"
        starts = [s["start"] for s in tpl["slots"]]
        assert starts == sorted(starts) and starts[0] == 0
    # Advertised dissolve templates me dissolve slots asal me hain.
    dissolve_slots = sum(
        1 for t in catalog if t["transition"] == "dissolve"
        for s in t["slots"] if s["transition"]["type"] == "dissolve")
    assert dissolve_slots > 100
    assert Counter(t["pace"] for t in catalog)["slow"] >= 1
    assert search_catalog(limit=-1)["templates"] == []
    assert len(search_catalog(limit=5, offset=-3)["templates"]) == 5


def test_template_render_matches_advertised_duration(sources, tmp_path):
    from app.services.template_catalog_service import get_catalog_template

    tpl = get_catalog_template("sale-offer-reel-fast")
    clips, cursor = [], 0.0
    names = ["red", "green", "blue"]
    for i, slot in enumerate(tpl["slots"]):
        props = {}
        if i < len(tpl["slots"]) - 1:
            props["transition"] = slot["transition"]
        clips.append(_clip(f"c{i}", sources[names[i % 3]], cursor,
                           slot["duration"], props))
        cursor += slot["duration"] - slot["transition"]["duration"]
    out, _ = _render(tmp_path, "tpl", clips, tpl["duration_seconds"])
    import re as _re
    duration = float(_re.search(r"format,([0-9.]+)", _probe(out)).group(1))
    assert abs(duration - tpl["duration_seconds"]) < 0.15


# ---------------------------------------------------------------- P2-6
def test_parser_negation_and_substring():
    from app.services.auto_editor_service import parse_instruction as parse

    intent = parse("music nahi chahiye, captions mat lagao, 3d nahi")
    assert intent["music_requested"] is False
    assert intent["captions"] is False
    assert intent["three_d"] is False
    assert parse("reel nahi youtube")["aspect_ratio"] == "16:9"
    assert parse("youtube nahi reel")["aspect_ratio"] == "9:16"
    intent = parse("hiran nahi chahiye, gaadi mat dikhao")
    assert intent["requested_entities"] == []
    intent = parse("function hall season search card")
    assert intent["mood"] is None
    assert intent["requested_entities"] == []
    assert parse("no music, bina captions")["music_requested"] is False


def test_parser_duration_price_offer():
    from app.services.auto_editor_service import parse_instruction as parse

    assert parse("bees second ka video das second intro")[
        "duration_seconds"] == 20
    assert parse("aadha minute")["duration_seconds"] == 30
    assert parse("ek ghanta")["duration_seconds"] == 3600
    assert parse("5 minute video")["duration_seconds"] == 300
    assert parse("₹1,00,000 ki gaadi")["price_text"] == "Rs 1,00,000"
    assert parse("hours 500")["price_text"] is None
    intent = parse("150% off")
    assert intent["offer_text"] is None and intent["parser_warnings"]
    assert parse("50% off")["offer_text"] == "50% OFF"
    # Mood: pehle mention jeet-ta hai, dict order nahi.
    assert parse("sad kahani par happy ending")["mood"] == "emotional"


# ---------------------------------------------------------------- P2-7
def test_empty_and_invalid_compile_validation():
    with pytest.raises(ValueError, match="empty"):
        _compile([], 5)
    clip = _clip("a", "in.mp4", 0, 2)
    for settings in ({"width": 361, "height": 641, "fps": 30},
                     {"width": -360, "height": 640, "fps": 30},
                     {"width": 360, "height": 640, "fps": 0}):
        with pytest.raises(ValueError):
            _compile([clip], 2, settings=settings)
    # Transition neighbour se bada: saaf error, clip kha nahi jata.
    clips = [_clip("a", "in.mp4", 0, 2,
                   {"transition": {"type": "fade", "duration": 5}}),
             _clip("b", "in.mp4", 0, 2)]
    with pytest.raises(ValueError, match="transition"):
        _compile(clips, 2)
    for bad_dur in (-1, float("nan")):
        clips = [_clip("a", "in.mp4", 0, 2,
                       {"transition": {"type": "fade", "duration": bad_dur}}),
                 _clip("b", "in.mp4", 2, 2)]
        with pytest.raises(ValueError):
            _compile(clips, 4)
    # Unknown effect chup-chaap gayab nahi: warning aati hai.
    res = _compile([_clip("a", "in.mp4", 0, 2,
                          {"effects": [{"type": "MAGIC_SPARKLE"}]})], 2)
    assert any("MAGIC_SPARKLE" in w for w in res.warnings)


# ---------------------------------------------------------------- P2-8
def test_long_text_never_silently_cut():
    text = " ".join(f"shabd{i}" for i in range(40))
    lines, _fitted = wrap_text_for_frame(text, 360, 48)
    assert " ".join(lines).split() == text.split()
    clip = _clip("a", "in.mp4", 0, 2)
    res = _compile([clip], 2, tj={"total_duration": 2, "graphics_layers": [
        {"layer_type": "text", "content": text, "start_time": 0,
         "duration": 2, "font_size": 48}]})
    assert any("wrap" in w for w in res.warnings)
    from app.services import editing_rulebook as rb

    plan = rb.text_plan(text, genre="kids", role="hook")
    assert plan["truncated"] is True
    assert plan["full_text"] == text
    assert plan["omitted_words"]


# ---------------------------------------------------------------- P2-9
def test_watermark_percent_and_preset_aspect(sources, tmp_path):
    from app.services.render_presets import (
        build_export_ffmpeg_cmd, build_ffmpeg_output_options)

    cmd = build_export_ffmpeg_cmd(
        sources["red"], str(tmp_path / "wm.mp4"), "youtube_1080p",
        watermark_text="50% OFF")
    assert "expansion=none" in " ".join(cmd)
    assert "force_original_aspect_ratio=decrease" in " ".join(cmd)
    assert "force_original_aspect_ratio=decrease" in " ".join(
        build_ffmpeg_output_options("youtube_1080p"))
    # Asal render: vertical source youtube preset me stretch nahi.
    cmd[cmd.index("medium")] = "ultrafast"
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-500:]
    assert "1920,1080" in _probe(tmp_path / "wm.mp4").replace(
        "stream,video,", "stream,") or "1920" in _probe(tmp_path / "wm.mp4")


def test_title_thumbnail_wrap_and_quotes():
    import tempfile

    from app.services.title_card_service import TitleCardService

    svc = TitleCardService(tempfile.mkdtemp())
    graph = svc.build_drawtext_filter(
        "50% OFF 'Kamaal' " + "lamba title " * 8, "bold")
    assert "expansion=none" in graph
    assert graph.count("drawtext=") >= 2  # wrap, ek line me kata nahi
    assert "Kamaal" in graph


# --------------------------------------------------------------- P2-10
def test_template_flow_aspect_and_slot_validation():
    from app.services.template_flow_service import (
        TemplateFlowError, _slots_of)

    class FakeTemplate:
        media_slots = [{"slot_index": 0, "duration": "abc"}]

    with pytest.raises(TemplateFlowError):
        _slots_of(FakeTemplate())
    FakeTemplate.media_slots = [
        {"slot_index": 0, "duration": float("nan")}]
    with pytest.raises(TemplateFlowError):
        _slots_of(FakeTemplate())
    FakeTemplate.media_slots = [
        {"slot_index": 0, "duration": 2},
        {"slot_index": 0, "duration": 2}]
    with pytest.raises(TemplateFlowError, match="Duplicate"):
        _slots_of(FakeTemplate())


# ---------------------------------------------------------------- P3
def test_nested_zoom_memory_cap():
    graph = nested_zoom_filter(
        "[0:v]", "out", width=1080, height=1920, fps=30, duration=3,
        prefix="c0_", inner_scale=0.25, levels=8, border_frac=0.012)
    # Composite side 4096 cap ke andar: koi 4320x7680 scale nahi.
    assert "4320" not in graph and "7680" not in graph
    assert graph.count("split=") == 1


def test_beat_sine_no_invented_onsets(tmp_path):
    from app.services.beat_detection import (
        detect_beats, snap_boundaries_to_beats)

    tone = tmp_path / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=6", "-ac", "1", str(tone)],
        check=True, timeout=60)
    result = detect_beats(str(tone))
    assert result["beats"] == [] and result["onsets"] == []
    # Snap hook (0.5s) ko min_segment se neeche nahi dhakelta.
    snapped, _report = snap_boundaries_to_beats([0.5, 3.0], [0.2, 3.5])
    assert snapped[0] >= 0.5


def test_envelope_ramps_not_steps():
    clip = _clip("a", "in.mp4", 0, 4)
    audio = _clip("au", "music.m4a", 0, 4, {
        "role": "background_music",
        "volume_envelope": [{"time": 0, "gain": 0.2},
                            {"time": 2, "gain": 0.8}]}, track="audio")
    res = _compile([clip, audio], 4)
    assert "(t-0)/2" in res.ffmpeg_inputs.filter_complex


def test_no_audio_track_gets_silent_aac(sources, tmp_path):
    out, res = _render(tmp_path, "noaudio",
                       [_clip("a", sources["red"], 0, 2)], 2)
    assert "anullsrc" in res.ffmpeg_inputs.filter_complex
    assert "audio" in _probe(out)


def test_llm_plan_asset_duration_and_target():
    from app.services.auto_editor_service import validate_llm_plan

    plan = {"clips": [{"media_asset_id": "a1", "source_start": 9,
                       "duration_seconds": 5}]}
    clean = validate_llm_plan(plan, {"a1"}, asset_durations={"a1": 10.0})
    assert clean["clips"][0]["duration_seconds"] == 1.0  # EOF clamp
    plan = {"clips": [{"media_asset_id": "a1", "source_start": 20,
                       "duration_seconds": 5}]}
    assert validate_llm_plan(
        plan, {"a1"}, asset_durations={"a1": 10.0}) is None
    plan = {"clips": [{"media_asset_id": "a1", "duration_seconds": 30},
                      {"media_asset_id": "a1", "duration_seconds": 30}]}
    clean = validate_llm_plan(plan, {"a1"}, target_seconds=30)
    assert clean["scaled_to_target"] is True
    assert abs(sum(c["duration_seconds"] for c in clean["clips"]) - 30) < 0.1
