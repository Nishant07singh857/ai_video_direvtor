"""Photo-card beat templates (2027-01-01 reel-format research).

Numbered photo slots on solid-colour cards with an intro text line
and hard beat cuts — structure inspired by trending CapCut/IG
photo-slot templates, original texts/colours only.
"""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.template_catalog_service import (
    build_catalog, get_catalog_template, search_catalog)
from video_engine.rendering.timeline_to_ffmpeg import (
    ResolvedClip, TimelineCompiler)

SETTINGS = {"width": 360, "height": 640, "fps": 30, "preset": "ultrafast"}
SLUGS = ["ig-photo-card-beat-reel", "shop-photo-card-reel",
         "coaching-photo-card-reel", "travel-photo-card-reel"]


def test_photo_card_catalog_shape():
    assert len(build_catalog()) == 200
    for slug in SLUGS:
        tpl = get_catalog_template(slug)
        assert tpl is not None and tpl["photo_card"] is True
        assert tpl["aspect_ratio"] == "9:16"
        assert tpl["duration_seconds"] == 12.0
        assert tpl["slot_count"] == 7  # intro + photo 1..6
        assert tpl["slots"][0]["photo_card"]["intro"] is True
        assert [s["photo_card"]["photo_number"]
                for s in tpl["slots"]] == list(range(7))
        colors = [s["photo_card"]["color"] for s in tpl["slots"]]
        assert len(set(colors)) == 7
        final = sum(s["duration"] for s in tpl["slots"]) - sum(
            s["transition"]["duration"] for s in tpl["slots"])
        assert abs(final - 12.0) < 0.01
    # Instagram section alag rehta hai; business/travel library me.
    assert get_catalog_template(SLUGS[0])["section"] == "instagram"
    assert get_catalog_template(SLUGS[1])["section"] == "library"
    assert search_catalog(q="photo-card")["total"] == 4
    kinds = [s["slot_kind"]
             for s in get_catalog_template(SLUGS[1])["slots"]]
    assert "offer_price" in kinds and "cta" in kinds


def _clip(cid, path, start, dur, props):
    return ResolvedClip(
        clip_id=cid, track_type="video", source_path=path,
        source_start=0, source_end=dur, source_duration=dur,
        timeline_start=start, timeline_end=start + dur,
        timeline_duration=dur, sequence_order=0,
        properties=props, track_index=0)


def test_photo_card_render_solid_color_background(tmp_path):
    img = tmp_path / "photo.png"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=white:s=200x200", "-frames:v", "1", str(img)],
        check=True, timeout=60)
    tpl = get_catalog_template("ig-photo-card-beat-reel")
    clips, cursor = [], 0.0
    for i, slot in enumerate(tpl["slots"][:3]):
        props = {"photo_card": slot["photo_card"]}
        if i < 2:
            props["transition"] = {"type": "hard_cut", "duration": 0.0}
        clips.append(_clip(f"c{i}", str(img), cursor,
                           slot["duration"], props))
        cursor += slot["duration"]
    res = TimelineCompiler().compile(
        {"total_duration": cursor}, clips, SETTINGS)
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for inp, opts in zip(res.ffmpeg_inputs.inputs,
                         res.ffmpeg_inputs.input_options):
        cmd += opts + ["-i", inp]
    cmd += ["-filter_complex", res.ffmpeg_inputs.filter_complex]
    cmd += res.ffmpeg_inputs.output_mapping + res.ffmpeg_inputs.output_options
    out = tmp_path / "card.mp4"
    cmd.append(str(out))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-600:]
    # Slot 1 background is solid yellow (#facc15): corner pixel check.
    t = tpl["slots"][0]["duration"] + 0.3
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(out),
         "-frames:v", "1", "-vf", "crop=8:8:0:0,scale=1:1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, timeout=60)
    r, g, b = list(proc.stdout[:3])
    assert r > 200 and g > 160 and b < 80, (r, g, b)


def test_photo_card_color_injection_rejected(tmp_path):
    img = tmp_path / "photo.png"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=white:s=64x64", "-frames:v", "1", str(img)],
        check=True, timeout=60)
    clip = _clip("c0", str(img), 0, 2,
                 {"photo_card": {"color": "red,negate"}})
    with pytest.raises(ValueError, match="photo_card.color"):
        TimelineCompiler().compile(
            {"total_duration": 2}, [clip], SETTINGS)
