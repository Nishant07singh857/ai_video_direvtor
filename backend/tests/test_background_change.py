"""Background change option har template me (2027-01-01 order).

User apni pasand ka background badal sake, apna khud ka daal sake,
khud adjust kar sake -- rang/gradient/apni photo-video/blur/
transparent + zoom/position/blur/brightness/opacity/overlay,
poori video ya ek slot, panel se ya bolkar ("background neela
karo").  Render pixel proof: background rang asal me badla.
"""
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.models.media import MediaAsset, MediaStatus, MediaType
from app.services.auto_editor_service import parse_instruction
from app.services.background_service import (
    BackgroundError, apply_background, clean_background,
    parse_background_instruction)
from video_engine.rendering.background import validate_background
from video_engine.rendering.timeline_to_ffmpeg import (
    ResolvedClip, TimelineCompiler)

SETTINGS = {"width": 360, "height": 640, "fps": 30,
            "preset": "ultrafast"}


# ── Validation / security ────────────────────────────────────────────

def test_validate_all_types_and_adjust():
    assert validate_background(None) is None
    assert validate_background({"type": "none"}) is None
    solid = validate_background({"type": "solid", "color": "#1e90ff",
                                 "fg_scale": 0.5, "overlay": -0.4})
    assert solid["color"] == "#1E90FF" and solid["fg_scale"] == 0.5
    grad = validate_background({"type": "gradient", "preset": "sunset"})
    assert grad["color"] == "#FF7E5F" and grad["direction"] == "vertical"
    blur = validate_background({"type": "blur"})
    assert blur["blur"] == 18.0  # blur type ka default
    media = validate_background({
        "type": "media", "media_asset_id": "abc-123",
        "storage_key": "media/x.jpg", "fit": "fit", "scale": 2})
    assert media["fit"] == "fit" and media["scale"] == 2.0
    assert validate_background({"type": "transparent"})["type"] \
        == "transparent"


@pytest.mark.parametrize("bad", [
    {"type": "solid", "color": "neela"},                 # naam nahi, hex
    {"type": "solid", "color": "#12345"},                # chhota hex
    {"type": "solid", "color": "red,negate"},            # filter injection
    {"type": "solid", "color": "#FF0000:drawtext=x"},    # injection
    {"type": "gradient", "color": "#FF0000", "color2": "blue"},
    {"type": "gradient", "direction": "gol-gol"},
    {"type": "gradient", "preset": "rainbow"},
    {"type": "media"},                                   # asset nahi
    {"type": "media", "media_asset_id": "a",
     "storage_key": "../secret"},                        # path traversal
    {"type": "solid", "color": "#FF0000", "scale": 99},
    {"type": "solid", "color": "#FF0000", "blur": -1},
    {"type": "solid", "color": "#FF0000", "opacity": 2},
    {"type": "solid", "color": "#FF0000", "position_x": "1,negate"},
    {"type": "solid", "color": "#FF0000", "fg_scale": True},
    {"type": "solid", "color": "#FF0000", "fit": "kheencho"},
    {"type": "video-wall"},
    "neela",
])
def test_validate_rejects_bad_and_injection(bad):
    with pytest.raises(ValueError):
        validate_background(bad)
    if bad == {"type": "media"}:
        # Asset resolve baad me hota hai (background_asset_id alag
        # field); bina asset ke resolve 422 deta hai (API test me).
        assert clean_background(bad)["type"] == "media"
        return
    with pytest.raises(BackgroundError) as exc:
        clean_background(bad)
    assert exc.value.status_code == 422


# ── Hinglish bolkar ──────────────────────────────────────────────────

def test_parse_background_hinglish():
    cfg = parse_background_instruction(
        "15 second reel banao, background neela karo")
    assert cfg["type"] == "solid" and cfg["color"] == "#1E6FDB"
    cfg = parse_background_instruction("background ka rang laal rakho")
    assert cfg["color"] == "#D92323"
    cfg = parse_background_instruction(
        "gradient background lagao neela se gulabi")
    assert cfg["type"] == "gradient"
    assert cfg["color"] == "#1E6FDB" and cfg["color2"] == "#F28BB4"
    cfg = parse_background_instruction("background blur karo zyada")
    assert cfg["type"] == "blur" and cfg["blur"] == 32.0
    cfg = parse_background_instruction("apna background lagao")
    assert cfg["type"] == "media" and cfg["needs_asset"] is True
    cfg = parse_background_instruction(
        "background #00FF00 karo aur background andhera karo")
    assert cfg["color"] == "#00FF00" and cfg["overlay"] == -0.45
    cfg = parse_background_instruction("transparent background chahiye")
    assert cfg["type"] == "transparent"
    # Music background-change nahi hai; negation par kuch nahi.
    assert parse_background_instruction(
        "background music lagao, happy video") is None
    assert parse_background_instruction(
        "background nahi badalna, waisa hi rakho") is None
    assert parse_background_instruction("30 second reel banao") is None
    intent = parse_instruction("reel banao background hara karo")
    assert intent["background"]["color"] == "#1E9E4A"


def test_apply_background_scope():
    clips = [{"properties": {"slot_index": i, "photo_card": {"x": 1},
                             "ken_burns": {}}} for i in range(3)]
    cfg = clean_background({"type": "solid", "color": "#0000FF"})
    assert apply_background(clips, cfg, scope="all") == 3
    assert all(c["properties"]["background"]["color"] == "#0000FF"
               for c in clips)
    # User background template card/ken-burns ko hata deta hai.
    assert all("photo_card" not in c["properties"] for c in clips)
    clips2 = [{"properties": {"slot_index": i}} for i in range(3)]
    assert apply_background(clips2, cfg, scope="slot",
                            slot_index=1) == 1
    assert "background" not in clips2[0]["properties"]
    assert "background" in clips2[1]["properties"]
    with pytest.raises(BackgroundError):
        apply_background(clips2, cfg, scope="slot", slot_index=9)
    with pytest.raises(BackgroundError):
        apply_background(clips2, cfg, scope="aadha")


# ── Render pixel proof ───────────────────────────────────────────────

def _make(tmp_path, name, lavfi, frames=1):
    path = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", lavfi,
         "-frames:v", str(frames), str(path)],
        check=True, timeout=60)
    return str(path)


def _render(tmp_path, name, fg_path, props, dur=2.0):
    clip = ResolvedClip(
        clip_id="c0", track_type="video", source_path=fg_path,
        source_start=0, source_end=dur, source_duration=dur,
        timeline_start=0, timeline_end=dur, timeline_duration=dur,
        sequence_order=0, properties=props, track_index=0)
    res = TimelineCompiler().compile(
        {"total_duration": dur}, [clip], SETTINGS)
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
    assert proc.returncode == 0, proc.stderr[-500:]
    return str(out)


def _pixel(video, x, y, at=1.0):
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(at), "-i", video,
         "-vf", f"crop=2:2:{x}:{y},scale=1:1", "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, timeout=60).stdout
    assert len(out) >= 3
    return list(out[:3])


def test_render_solid_gradient_media_blur_transparent(tmp_path):
    fg = _make(tmp_path, "fg.png", "color=c=white:s=200x200")
    # Solid: kone neele, beech me photo safed.
    v = _render(tmp_path, "solid", fg,
                {"background": {"type": "solid", "color": "#0000FF"}})
    assert _pixel(v, 5, 5)[2] > 200 and _pixel(v, 5, 5)[0] < 60
    assert _pixel(v, 180, 320)[0] > 200
    # Gradient: upar laal, neeche neela.
    v = _render(tmp_path, "grad", fg, {"background": {
        "type": "gradient", "color": "#FF0000", "color2": "#0000FF"}})
    top, bottom = _pixel(v, 5, 5), _pixel(v, 5, 630)
    assert top[0] > 180 and top[2] < 80
    assert bottom[2] > 180 and bottom[0] < 80
    # Apni photo background: hara kone.
    bg = _make(tmp_path, "bg.png", "color=c=0x00C800:s=300x100")
    v = _render(tmp_path, "media", fg, {
        "background": {"type": "media", "media_asset_id": "a1",
                       "storage_key": "k"},
        "background_path": bg})
    corner = _pixel(v, 5, 5)
    assert corner[1] > 150 and corner[0] < 80
    # Apna video background (chhota video loop hota hai).
    bgv = tmp_path / "bg.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=0xC800C8:s=160x160:r=10:d=0.5", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(bgv)], check=True, timeout=60)
    v = _render(tmp_path, "mediav", fg, {
        "background": {"type": "media", "media_asset_id": "a2",
                       "storage_key": "k2"},
        "background_path": str(bgv)}, dur=2.0)
    corner = _pixel(v, 5, 5, at=1.8)  # loop ke baad bhi background
    assert corner[0] > 120 and corner[2] > 120 and corner[1] < 80
    # Blur: laal photo ka blurred background kone me laal-ish.
    red = _make(tmp_path, "red.png", "color=c=0xFF0000:s=200x200")
    v = _render(tmp_path, "blur", red,
                {"background": {"type": "blur", "blur": 20}})
    corner = _pixel(v, 5, 5)
    assert corner[0] > 150 and corner[1] < 90
    # Transparent: kone kaala (neeche kuch nahi), photo beech me.
    v = _render(tmp_path, "transp", fg,
                {"background": {"type": "transparent"}})
    assert max(_pixel(v, 5, 5)) < 40
    assert _pixel(v, 180, 320)[0] > 200


def test_render_adjust_overlay_opacity_position(tmp_path):
    fg = _make(tmp_path, "fg.png", "color=c=white:s=200x200")
    # Dark overlay: laal background aadha andhera (~127,0,0).
    v = _render(tmp_path, "dark", fg, {"background": {
        "type": "solid", "color": "#FF0000", "overlay": -0.5,
        "fg_scale": 0.5, "fg_position_x": -1}})
    corner = _pixel(v, 350, 5)
    assert 80 < corner[0] < 180 and corner[1] < 60
    # fg left par hai: left-beech safed, right-beech background.
    assert _pixel(v, 45, 320)[0] > 200
    assert _pixel(v, 320, 320)[0] < 180
    # Opacity 0.5: neela background kaale par aadha.
    v = _render(tmp_path, "op", fg, {"background": {
        "type": "solid", "color": "#0000FF", "opacity": 0.5}})
    corner = _pixel(v, 5, 5)
    assert 60 < corner[2] < 190
    # Brightness -0.5: safed background grey-ish.
    v = _render(tmp_path, "bright", fg, {"background": {
        "type": "solid", "color": "#FFFFFF", "brightness": -0.5}})
    corner = _pixel(v, 5, 5)
    assert 60 < corner[0] < 200


def test_compiler_rejects_injection_and_missing_media(tmp_path):
    fg = _make(tmp_path, "fg.png", "color=c=white:s=100x100")
    clip = ResolvedClip(
        clip_id="c0", track_type="video", source_path=fg,
        source_start=0, source_end=1, source_duration=1,
        timeline_start=0, timeline_end=1, timeline_duration=1,
        sequence_order=0,
        properties={"background": {"type": "solid",
                                   "color": "red,negate"}},
        track_index=0)
    with pytest.raises(ValueError):
        TimelineCompiler().compile({"total_duration": 1}, [clip],
                                   SETTINGS)
    clip.properties = {"background": {
        "type": "media", "media_asset_id": "a", "storage_key": "k"}}
    with pytest.raises(ValueError, match="background"):
        TimelineCompiler().compile({"total_duration": 1}, [clip],
                                   SETTINGS)


# ── API: auto-editor + catalog template (har template) ──────────────

async def _asset(db, project, name, media_type=MediaType.IMAGE):
    asset = MediaAsset(
        id=uuid.uuid4(), project_id=project.id,
        original_filename=name,
        storage_key=f"media/{uuid.uuid4()}-{name}",
        media_type=media_type,
        mime_type="image/jpeg" if media_type == MediaType.IMAGE
        else "video/mp4",
        file_size=1000, checksum="x" * 64,
        duration=None if media_type == MediaType.IMAGE else 12.0,
        width=1080, height=1920, fps=30, status=MediaStatus.READY)
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


@pytest.mark.asyncio
async def test_api_background_solid_and_bolkar(client, auth_headers,
                                               db_session, test_project):
    photo = await _asset(db_session, test_project, "photo.jpg")
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "15 second vertical reel banao",
              "media_asset_ids": [str(photo.id)], "render": "none",
              "background": {"type": "gradient", "preset": "ocean",
                             "fg_scale": 0.7}})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["background"]["type"] == "gradient"
    clips = data["timeline"]["tracks"][0]["clips"]
    assert all(c["properties"]["background"]["color"] == "#1E3C72"
               for c in clips)
    assert any("gradient" in e.lower() for e in data["explanations"])
    # Bolkar bhi:
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "15 second reel, background neela karo",
              "media_asset_ids": [str(photo.id)], "render": "none"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["background"]["color"] == "#1E6FDB"
    # Galat rang: saaf 422.
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "reel banao",
              "media_asset_ids": [str(photo.id)], "render": "none",
              "background": {"type": "solid", "color": "neela"}})
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_api_background_media_asset_and_slot(
        client, auth_headers, db_session, test_project):
    photo = await _asset(db_session, test_project, "photo.jpg")
    bg = await _asset(db_session, test_project, "mera-background.jpg")
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "15 second reel, apna background lagao",
              "media_asset_ids": [str(photo.id)], "render": "none",
              "background": {"type": "media", "fit": "fill",
                             "scale": 1.2, "blur": 5},
              "background_asset_id": str(bg.id),
              "background_scope": "slot", "background_slot": 0})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["background"]["media_asset_id"] == str(bg.id)
    assert data["background"]["storage_key"] == bg.storage_key
    clips = data["timeline"]["tracks"][0]["clips"]
    assert "background" in clips[0]["properties"]
    assert all("background" not in c["properties"]
               for c in clips[1:])
    # Dusre project ka asset background nahi ban sakta.
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "reel banao",
              "media_asset_ids": [str(photo.id)], "render": "none",
              "background": {"type": "media"},
              "background_asset_id": str(uuid.uuid4())})
    assert resp.status_code == 404, resp.text
    # Apna background manga par asset chuna nahi: warning, invent nahi.
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "15 second reel, apna background lagao",
              "media_asset_ids": [str(photo.id)], "render": "none"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["background"] is None
    assert any("background" in w.lower()
               for w in resp.json()["warnings"])


@pytest.mark.asyncio
async def test_api_catalog_template_background_override(
        client, auth_headers, db_session, test_project):
    """Photo-card template par bhi user background card rang badalta
    hai -- instruction ke saath aur bina instruction ke bhi."""
    photos = [await _asset(db_session, test_project, f"p{i}.jpg")
              for i in range(3)]
    ids = [str(p.id) for p in photos]
    resp = await client.post(
        "/api/v1/templates/catalog/ig-photo-card-beat-reel/apply",
        headers=auth_headers,
        json={"project_id": str(test_project.id),
              "media_asset_ids": ids,
              "instruction": "photo card reel banao",
              "render": "none",
              "background": {"type": "solid", "color": "#123456"}})
    assert resp.status_code == 201, resp.text
    clips = resp.json()["timeline"]["tracks"][0]["clips"]
    assert all(c["properties"]["background"]["color"] == "#123456"
               for c in clips)
    assert all("photo_card" not in c["properties"] for c in clips)
    # Bina instruction: template-flow rasta, wahi background option.
    resp = await client.post(
        "/api/v1/templates/catalog/shop-photo-card-reel/apply",
        headers=auth_headers,
        json={"project_id": str(test_project.id),
              "media_asset_ids": ids, "render": "none",
              "background": {"type": "blur", "blur": 25},
              "background_scope": "slot", "background_slot": 1})
    assert resp.status_code == 201, resp.text
    clips = resp.json()["timeline"]["tracks"][0]["clips"]
    assert clips[1]["properties"]["background"]["type"] == "blur"
    assert "background" not in clips[0]["properties"]
