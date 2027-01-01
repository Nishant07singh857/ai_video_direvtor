"""Animation system -- video sad/static na lage (2027-01-01 order).

User: "animation bhi karwao app se kyuki bahut sad lag raha".
Default ON mazedaar: photo Ken Burns zoom/pan (background mode me
bhi), card entrance bounce/pop/slide/flip har slot alag, text
pop/bounce/typewriter/word-by-word/glow, background confetti/
stars/shapes/pulse/gradient shift, animated transition beat par.
Style mazedaar/professional/shaant, speed/intensity control,
band karne ka option, bolkar bhi ("animation tez karo").

Frame-difference proof: animated render ke frame asal me badalte
hain, band kiye hue ke nahi (static photo par).
"""
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.models.media import MediaAsset, MediaStatus, MediaType
from app.services.animation_service import (
    AnimationError, animated_transition, apply_animation,
    clean_animation, parse_animation_instruction,
    resolve_animation_config)
from app.services.auto_editor_service import parse_instruction
from video_engine.rendering.animation import (
    resolve_animation, validate_animation)
from video_engine.rendering.timeline_to_ffmpeg import (
    ResolvedClip, TimelineCompiler)

SETTINGS = {"width": 360, "height": 640, "fps": 30,
            "preset": "ultrafast"}


# ── Validation / security ────────────────────────────────────────────

def test_validate_styles_and_defaults():
    assert validate_animation(None) is None
    cfg = validate_animation({})
    assert cfg["enabled"] is True and cfg["style"] == "mazedaar"
    assert cfg["speed"] == 1.0 and cfg["entrance"] == "auto"
    off = validate_animation({"enabled": False})
    assert off["enabled"] is False
    pro = validate_animation({"style": "professional", "speed": 2,
                              "entrance": "bounce",
                              "background_fx": "confetti"})
    assert pro["speed"] == 2.0 and pro["entrance"] == "bounce"
    assert validate_animation(True)["enabled"] is True


@pytest.mark.parametrize("bad", [
    {"style": "dhamakedaar"},
    {"entrance": "udaan"},
    {"photo_motion": "ghoomna"},
    {"text_animation": "nachna"},
    {"background_fx": "aag"},
    {"transition_style": "teleport"},
    {"speed": 99},
    {"speed": "tez,negate"},          # filter injection
    {"intensity": -1},
    {"intensity": True},
    {"enabled": "haan"},
    "mazedaar",
])
def test_validate_rejects_bad_and_injection(bad):
    with pytest.raises(ValueError):
        validate_animation(bad)
    with pytest.raises(AnimationError) as exc:
        clean_animation(bad)
    assert exc.value.status_code == 422


def test_resolve_pattern_har_slot_alag():
    cfg = validate_animation({"style": "mazedaar"})
    entrances = [resolve_animation(cfg, i)["entrance"]
                 for i in range(6)]
    assert entrances == ["bounce", "pop", "slide_up", "flip",
                         "slide_left", "slide_right"]
    motions = [resolve_animation(cfg, i)["photo_motion"]
               for i in range(4)]
    assert len(set(motions)) >= 3  # zoom/pan badalta rahe
    # User ka chuna hua auto ko haraata hai.
    cfg2 = validate_animation({"entrance": "flip"})
    assert resolve_animation(cfg2, 0)["entrance"] == "flip"
    shaant = validate_animation({"style": "shaant"})
    assert resolve_animation(shaant, 3)["entrance"] == "fade_zoom"


def test_parse_animation_hinglish():
    assert parse_animation_instruction("reel banao") is None
    tez = parse_animation_instruction("animation tez karo")
    assert tez["enabled"] and tez["speed"] > 1
    band = parse_animation_instruction("animation band karo")
    assert band["enabled"] is False
    bounce = parse_animation_instruction("bounce animation lagao")
    assert bounce["entrance"] == "bounce"
    confetti = parse_animation_instruction("confetti animation lagao")
    assert confetti["background_fx"] == "confetti"
    pro = parse_animation_instruction("professional animation rakho")
    assert pro["style"] == "professional"
    dheere = parse_animation_instruction("animation dheere karo")
    assert dheere["speed"] < 1
    # parse_instruction intent me bhi aata hai.
    intent = parse_instruction("15 second reel, animation tez karo")
    assert intent["animation"]["speed"] > 1


def test_resolve_config_default_on_and_off_jeet_ta_hai():
    # Kuch na bolo: default ON mazedaar.
    cfg = resolve_animation_config(None, "reel banao")
    assert cfg["enabled"] and cfg["style"] == "mazedaar"
    # Bolkar band: band.
    cfg = resolve_animation_config(None, "animation band karo")
    assert cfg["enabled"] is False
    # Panel se OFF bheja: instruction tez bole tab bhi OFF jeet-ta.
    cfg = resolve_animation_config(
        {"enabled": False}, "animation tez karo")
    assert cfg["enabled"] is False


def test_apply_animation_stamp_clips_and_text():
    clips = [{"properties": {"slot_index": i}} for i in range(3)]
    graphics = [
        {"layer_type": "text", "content": "Offer",
         "start_time": 0.0},
        {"layer_type": "text", "content": "CTA",
         "start_time": 3.0},
        {"layer_type": "shape", "content": None, "start_time": 0.0},
    ]
    cfg = resolve_animation_config(None)
    assert apply_animation(clips, graphics, cfg) == 3
    assert all(c["properties"]["animation"]["style"] == "mazedaar"
               for c in clips)
    assert graphics[0]["animation"]["type"] in (
        "bounce", "pop", "slide_up")
    assert "animation" not in graphics[2]
    # Band: text halka fade, clip stamp enabled=false.
    apply_animation(clips, graphics, {"enabled": False,
                                      **{k: v for k, v in cfg.items()
                                         if k != "enabled"}})
    assert clips[0]["properties"]["animation"]["enabled"] is False
    assert graphics[0]["animation"]["type"] == "fade"


def test_animated_transition_compensation_values():
    cfg = resolve_animation_config(None)
    trans = animated_transition(cfg, 0, 1.667, 1.667)
    assert trans["type"] == "zoom_punch"
    assert 0.08 <= trans["duration"] <= 0.45 * 1.667
    assert animated_transition(
        {**cfg, "enabled": False}, 0, 2, 2) is None
    assert animated_transition(
        {**cfg, "transition_style": "none"}, 0, 2, 2) is None
    whip = animated_transition(
        {**cfg, "transition_style": "whip_pan"}, 0, 2, 2)
    assert whip["type"] == "whip_pan"


# ── Render frame-difference proof ────────────────────────────────────

def _make(tmp_path, name, lavfi):
    path = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", lavfi,
         "-frames:v", "1", str(path)], check=True, timeout=60)
    return str(path)


def _render(tmp_path, name, fg_path, props, dur=2.0, graphics=None):
    clip = ResolvedClip(
        clip_id="c0", track_type="video", source_path=fg_path,
        source_start=0, source_end=dur, source_duration=dur,
        timeline_start=0, timeline_end=dur, timeline_duration=dur,
        sequence_order=0, properties=props, track_index=0)
    timeline = {"total_duration": dur}
    if graphics:
        timeline["graphics_layers"] = graphics
    res = TimelineCompiler().compile(timeline, [clip], SETTINGS)
    out = tmp_path / f"{name}.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for inp, opts in zip(res.ffmpeg_inputs.inputs,
                         res.ffmpeg_inputs.input_options):
        cmd += opts + ["-i", inp]
    cmd += ["-filter_complex", res.ffmpeg_inputs.filter_complex]
    cmd += res.ffmpeg_inputs.output_mapping
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=120)
    assert proc.returncode == 0, proc.stderr[-800:]
    return str(out)


def _frame(video, at):
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(at), "-i", video,
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-"], capture_output=True, timeout=60).stdout
    assert len(out) > 1000
    return out


def _diff_ratio(a, b):
    """Kitne pixel asal me badle (encoding noise se upar)."""
    n = min(len(a), len(b)) // 3
    changed = sum(
        1 for i in range(0, n * 3, 3)
        if abs(a[i] - b[i]) > 12 or abs(a[i + 1] - b[i + 1]) > 12
        or abs(a[i + 2] - b[i + 2]) > 12)
    return changed / max(n, 1)


def _moves(video):
    """0.15s/0.8s/1.7s frames me kitne jode asal me badle."""
    frames = [_frame(video, t) for t in (0.15, 0.8, 1.7)]
    return sum(1 for a, b in ((0, 1), (1, 2), (0, 2))
               if _diff_ratio(frames[a], frames[b]) > 0.01)


def test_render_photo_card_animated_vs_static(tmp_path):
    fg = _make(tmp_path, "fg.png",
               "color=c=0xD92323:s=400x400,"
               "drawbox=x=100:y=100:w=200:h=200:color=white:t=fill")
    animated = _render(tmp_path, "card_anim", fg, {
        "photo_card": {"color": "#123A8F"},
        "animation": {"style": "mazedaar"}, "slot_index": 0})
    assert _moves(animated) == 3  # har joda badla: jeevant
    static = _render(tmp_path, "card_static", fg, {
        "photo_card": {"color": "#123A8F"},
        "animation": {"enabled": False}, "slot_index": 0})
    assert _moves(static) == 0  # band = bilkul sthir (purana sad)


def test_render_background_mode_photo_hilti_hai(tmp_path):
    """Pichhli kami: background mode me photo sthir thi."""
    fg = _make(tmp_path, "fg2.png",
               "color=c=0x1E9E4A:s=400x400,"
               "drawbox=x=100:y=100:w=200:h=200:color=yellow:t=fill")
    for name, bg in (
            ("bg_gradient", {"type": "gradient", "preset": "sunset"}),
            ("bg_solid", {"type": "solid", "color": "#123A8F"}),
            ("bg_blur", {"type": "blur", "blur": 18})):
        video = _render(tmp_path, name, fg, {
            "background": bg,
            "animation": {"style": "mazedaar"}, "slot_index": 1})
        assert _moves(video) == 3, name


def test_render_text_animation_typewriter_bounce_glow(tmp_path):
    fg = _make(tmp_path, "fg3.png", "color=c=0x222222:s=400x400")
    for anim_type in ("typewriter", "word_by_word", "bounce",
                      "glow", "pop"):
        graphics = [{
            "layer_type": "text", "content": "Dhamaka Offer Aaj Hi",
            "start_time": 0.0, "end_time": 2.0, "duration": 2.0,
            "font_size": 54, "font_color": "#FFFFFF",
            "font_family": "Arial", "position_x": 0.5,
            "position_y": 0.5,
            "animation": {"type": anim_type, "duration": 0.5,
                          "speed": 1.0, "intensity": 1.0}}]
        video = _render(
            tmp_path, f"text_{anim_type}", fg,
            {"background": {"type": "solid", "color": "#123A8F"},
             "animation": {"enabled": False}},
            graphics=graphics)
        assert _moves(video) >= 1, anim_type


def test_render_styles_professional_shaant(tmp_path):
    fg = _make(tmp_path, "fg4.png",
               "color=c=0x7B2D8B:s=400x400,"
               "drawbox=x=100:y=100:w=200:h=200:color=white:t=fill")
    for style in ("professional", "shaant"):
        video = _render(tmp_path, f"style_{style}", fg, {
            "photo_card": {"color": "#111827"},
            "animation": {"style": style}, "slot_index": 2})
        assert _moves(video) == 3, style


# ── API: default ON, OFF, bolkar, galat value ────────────────────────

async def _asset(db, project, name):
    asset = MediaAsset(
        id=uuid.uuid4(), project_id=project.id,
        original_filename=name,
        storage_key=f"media/{uuid.uuid4()}-{name}",
        media_type=MediaType.IMAGE, mime_type="image/jpeg",
        file_size=1000, checksum="x" * 64, duration=None,
        width=1080, height=1920, fps=30, status=MediaStatus.READY)
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


@pytest.mark.asyncio
async def test_api_animation_default_on_off_bolkar(
        client, auth_headers, db_session, test_project):
    photo = await _asset(db_session, test_project, "photo.jpg")
    # Kuch na bolo: default ON mazedaar har clip par.
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "15 second vertical reel banao",
              "media_asset_ids": [str(photo.id)], "render": "none"})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["animation"]["enabled"] is True
    assert data["animation"]["style"] == "mazedaar"
    clips = data["timeline"]["tracks"][0]["clips"]
    assert all(c["properties"]["animation"]["enabled"]
               for c in clips)
    assert any("animation" in e.lower()
               for e in data["explanations"])
    # Panel se OFF: static.
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "15 second reel banao",
              "media_asset_ids": [str(photo.id)], "render": "none",
              "animation": {"enabled": False}})
    assert resp.status_code == 201, resp.text
    assert resp.json()["animation"]["enabled"] is False
    # Bolkar tez + bounce.
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "15 second reel, bounce animation "
                             "tez karo",
              "media_asset_ids": [str(photo.id)], "render": "none"})
    assert resp.status_code == 201, resp.text
    anim = resp.json()["animation"]
    assert anim["entrance"] == "bounce" and anim["speed"] > 1
    # Galat style: saaf 422.
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "reel banao",
              "media_asset_ids": [str(photo.id)], "render": "none",
              "animation": {"style": "dhamakedaar"}})
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_api_catalog_photo_card_animated_transition(
        client, auth_headers, db_session, test_project):
    """Photo-card template: animated transition + total exact 12s."""
    photos = [await _asset(db_session, test_project, f"p{i}.jpg")
              for i in range(3)]
    ids = [str(p.id) for p in photos]
    resp = await client.post(
        "/api/v1/templates/catalog/ig-photo-card-beat-reel/apply",
        headers=auth_headers,
        json={"project_id": str(test_project.id),
              "media_asset_ids": ids,
              "instruction": "photo card reel banao",
              "render": "none"})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["animation"]["enabled"] is True
    clips = data["timeline"]["tracks"][0]["clips"]
    transitions = [c["properties"].get("transition")
                   for c in clips[:-1]]
    assert any(t and t["type"] in ("zoom_punch", "whip_pan",
                                   "cube_flip", "page_turn")
               for t in transitions), transitions
    # Advertised duration exact: overlap compensate hua.
    assert abs(data["timeline"]["total_duration"] - 12.0) < 0.05
    # Bina instruction (template-flow): wahi animation option.
    resp = await client.post(
        "/api/v1/templates/catalog/shop-photo-card-reel/apply",
        headers=auth_headers,
        json={"project_id": str(test_project.id),
              "media_asset_ids": ids, "render": "none",
              "animation": {"style": "professional", "speed": 1.5}})
    assert resp.status_code == 201, resp.text
    assert resp.json()["animation"]["style"] == "professional"
    clips = resp.json()["timeline"]["tracks"][0]["clips"]
    assert all(c["properties"]["animation"]["style"]
               == "professional" for c in clips)
