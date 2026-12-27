"""Kami fix: nested photo-inside-photo loop, exact slot-text timing,
user-audio beat detection + cut sync.

Renders are real ffmpeg renders of compiler output; frames are
compared numerically (loop frame vs first frame, inset presence,
text present before / absent after the segment boundary).
"""

import shutil
import subprocess
import uuid
import wave

import pytest

from app.models import MediaAsset, MediaStatus, MediaType
from app.services.beat_detection import detect_beats, snap_boundaries_to_beats
from app.services.template_catalog_service import get_catalog_template

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")
BASE = "/api/v1/templates"


def _run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return proc


def _photo(path):
    _run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i",
          "gradients=s=540x960:c0=0xE63946:c1=0xF1FA8C:c2=0x1D3557:"
          "c3=0x2A9D8F:x0=0:y0=0:x1=540:y1=960",
          "-frames:v", "1", str(path)])
    _run([FFMPEG, "-y", "-v", "error", "-i", str(path), "-vf",
          "drawbox=x=60:y=120:w=180:h=180:color=white:t=fill,"
          "drawbox=x=320:y=600:w=140:h=140:color=black:t=fill",
          str(path) + ".png"])
    shutil.move(str(path) + ".png", path)


def _frame(video, n, width, height):
    import numpy as np

    raw = subprocess.check_output(
        [FFMPEG, "-v", "error", "-i", str(video), "-vf",
         f"select='eq(n\\,{n})'", "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], timeout=60)
    return np.frombuffer(raw, dtype=np.uint8).reshape(
        height, width, 3).astype(float)


def _mad(a, b):
    import numpy as np

    return float(np.abs(a - b).mean())


def _click_track(path, bpm=120.0, seconds=10.0, first=0.25):
    import numpy as np

    sr = 44100
    x = np.zeros(int(sr * seconds))
    period = 60.0 / bpm
    k = 0
    while first + k * period < seconds:
        s = int((first + k * period) * sr)
        n = int(0.18 * sr)
        tt = np.arange(n) / sr
        seg = (np.sin(2 * np.pi * 120 * tt) * np.exp(-tt * 18)
               + 0.4 * np.sin(2 * np.pi * 800 * tt) * np.exp(-tt * 40))
        x[s:s + n] += seg[:max(0, min(n, len(x) - s))]
        k += 1
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sr)
        wav.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


# ---------------------------------------------------------------- catalog

def test_catalog_photo_inside_photo_is_nested_not_ken_burns():
    tpl = get_catalog_template("ig-photo-inside-photo-reel-fast")
    assert tpl["nested_zoom"] is True
    for slot in tpl["slots"]:
        assert slot["nested_zoom"]["inner_scale"] == 0.5
        assert slot["nested_zoom"]["seamless_loop"] is True
        assert slot["transition"]["type"] == "none"
    assert get_catalog_template("ig-beat-sync-reel-fast")["beat_sync"] is True


# ------------------------------------------------------------------- beat

@needs_ffmpeg
def test_beat_detection_click_track_and_pad_rejection(tmp_path):
    click = tmp_path / "click.wav"
    _click_track(click, bpm=120.0)
    result = detect_beats(click)
    assert result["bpm"] == pytest.approx(120.0, abs=3.0)
    assert len(result["beats"]) >= 18
    # Beats land on the true hits (0.25 + k*0.5) within 40 ms.
    for beat in result["beats"][:10]:
        nearest = 0.25 + round((beat - 0.25) / 0.5) * 0.5
        assert abs(beat - nearest) < 0.04

    import numpy as np

    sr = 44100
    tt = np.arange(sr * 6) / sr
    pad = 0.2 * np.sin(2 * np.pi * 220 * tt) * (
        0.8 + 0.2 * np.sin(2 * np.pi * 0.1 * tt))
    pad_path = tmp_path / "pad.wav"
    with wave.open(str(pad_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sr)
        wav.writeframes((pad * 32767).astype("<i2").tobytes())
    soft = detect_beats(pad_path)
    assert soft["beats"] == [] and soft["reason"]


def test_snap_boundaries_preserves_total_and_reports():
    beats = [0.25 + 0.5 * k for k in range(24)]
    snapped, report = snap_boundaries_to_beats([2.9, 3.1, 2.7, 3.3], beats)
    assert sum(snapped) == pytest.approx(12.0)
    bounds = [sum(snapped[:i + 1]) for i in range(3)]
    for bound in bounds:  # every internal cut exactly on a beat
        assert min(abs(bound - b) for b in beats) < 0.001
    assert all(r["snapped"] == 1.0 for r in report)
    # No beats -> unchanged, nothing invented.
    same, empty = snap_boundaries_to_beats([2.0, 2.0], [])
    assert same == [2.0, 2.0] and empty == []


# ------------------------------------------------------- compiler renders

def _compile_and_render(tmp_path, clips, graphics, width=540, height=960,
                        duration=4.0):
    from video_engine.rendering.timeline_to_ffmpeg import (
        TimelineCompiler)

    timeline = {"total_duration": duration, "graphics_layers": graphics}
    result = TimelineCompiler().compile(
        timeline, clips,
        {"width": width, "height": height, "fps": 30,
         "video_codec": "libx264", "preset": "veryfast", "crf": 18})
    graph = tmp_path / "graph.txt"
    graph.write_text(result.ffmpeg_inputs.filter_complex)
    out = tmp_path / "out.mp4"
    cmd = [FFMPEG, "-y", "-v", "error"]
    for opts, path in zip(result.ffmpeg_inputs.input_options,
                          result.ffmpeg_inputs.inputs):
        cmd += opts + ["-i", path]
    cmd += ["-/filter_complex", str(graph)]
    cmd += result.ffmpeg_inputs.output_mapping
    cmd += result.ffmpeg_inputs.output_options + [str(out)]
    _run(cmd)
    return out, result.ffmpeg_inputs.filter_complex


@needs_ffmpeg
def test_nested_zoom_render_loop_frame_matches_first(tmp_path):
    from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip

    photo = tmp_path / "photo.png"
    _photo(photo)
    # Two back-to-back loop clips (the template's slot sequence):
    # frame 120 is the second loop's first frame and must match
    # frame 0 -- that is the seamless-loop claim.
    clips = [ResolvedClip(
        clip_id=f"c{i}", track_type="video", source_path=str(photo),
        source_start=0.0, source_end=4.0, source_duration=4.0,
        timeline_start=4.0 * i, timeline_end=4.0 * i + 4.0,
        timeline_duration=4.0, sequence_order=i,
        properties={"nested_zoom": {"inner_scale": 0.5, "levels": 5,
                                    "border_frac": 0.012}})
        for i in range(2)]
    out, graph = _compile_and_render(tmp_path, clips, [], duration=8.0)
    assert "split=5" in graph and "overlay=x=(W-w)/2" in graph
    assert "pow(2" in graph and "zoompan" not in graph

    first = _frame(out, 0, 540, 960)
    loop = _frame(out, 120, 540, 960)
    mid = _frame(out, 60, 540, 960)
    # Seamless: loop frame ~identical, mid-zoom clearly different.
    assert _mad(first, loop) < 3.0
    assert _mad(first, mid) > 15.0
    # Masked inset present: white border row at the inset top edge
    # (inset spans y 240..720 at t=0) and centre differs from corner.
    border_row = first[238:244, 200:340].mean()
    assert border_row > 200
    assert _mad(first[400:560, 200:340], first[0:160, 0:140]) > 10.0


@needs_ffmpeg
def test_slot_text_exact_segment_boundary_render(tmp_path):
    from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip

    photo = tmp_path / "photo.png"
    _photo(photo)
    clips = [
        ResolvedClip(
            clip_id=f"c{i}", track_type="video", source_path=str(photo),
            source_start=0.0, source_end=2.0, source_duration=2.0,
            timeline_start=2.0 * i, timeline_end=2.0 * i + 2.0,
            timeline_duration=2.0, sequence_order=i,
            properties={"ken_burns": {"zoom_start": 1.0, "zoom_end": 1.0}})
        for i in range(2)]
    graphics = [
        {"layer_type": "text", "content": "PEHLA", "start_time": 0.0,
         "end_time": 2.0, "duration": 2.0, "font_size": 72,
         "font_color": "#FFFFFF", "position_x": 0.5, "position_y": 0.5},
        {"layer_type": "text", "content": "DUSRA", "start_time": 2.0,
         "end_time": 4.0, "duration": 2.0, "font_size": 72,
         "font_color": "#FFFFFF", "position_x": 0.5, "position_y": 0.5},
    ]
    out, graph = _compile_and_render(tmp_path, clips, graphics)
    assert "gte(t,0)*lt(t,2)" in graph and "between(t" not in graph
    before = _frame(out, 59, 540, 960)    # last frame of segment 1
    at = _frame(out, 60, 540, 960)        # boundary frame: only DUSRA
    after = _frame(out, 90, 540, 960)
    # Text region changes exactly at the boundary, then stays DUSRA.
    region = (slice(430, 530), slice(120, 420))
    assert _mad(before[region], at[region]) > 2.0
    assert _mad(at[region], after[region]) < _mad(before[region],
                                                   at[region])


# ------------------------------------------------------------ API end-to-end

async def _asset(db, project, name, media_type, duration=None):
    asset = MediaAsset(
        id=uuid.uuid4(), project_id=project.id, original_filename=name,
        storage_key=f"projects/{project.id}/{name}",
        mime_type="image/png" if media_type == MediaType.IMAGE
        else "audio/wav",
        checksum=f"chk-{name}", media_type=media_type,
        status=MediaStatus.READY, duration=duration,
        width=540, height=960, file_size=1024)
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


async def test_catalog_apply_nested_zoom_and_exact_text(
        client, auth_headers, test_project, db_session):
    photo = await _asset(db_session, test_project, "p.png",
                         MediaType.IMAGE)
    resp = await client.post(
        f"{BASE}/catalog/ig-photo-inside-photo-reel-fast/apply",
        headers=auth_headers,
        json={"project_id": str(test_project.id),
              "media_asset_ids": [str(photo.id)]})
    assert resp.status_code == 201, resp.text
    tl = resp.json()["timeline"]
    clips = tl["tracks"][0]["clips"]
    assert clips and all(
        c["properties"].get("nested_zoom") for c in clips)
    assert all("transition" not in c["properties"] for c in clips)
    assert all("ken_burns" not in c["properties"] for c in clips)
    # Text layers tile the segments exactly: end == next start.
    layers = sorted(tl["graphics_layers"], key=lambda g: g["start_time"])
    assert len(layers) == len(clips)
    for layer, clip in zip(layers, clips):
        assert layer["start_time"] == clip["timeline_start"]
        assert layer["end_time"] == pytest.approx(
            clip["timeline_start"] + clip["timeline_duration"])
    for prev, nxt in zip(layers, layers[1:]):
        assert prev["end_time"] == nxt["start_time"]


@needs_ffmpeg
async def test_catalog_apply_beat_sync_user_audio(
        client, auth_headers, test_project, db_session, tmp_path,
        monkeypatch):
    from app.services.storage import get_storage_service

    storage = get_storage_service()
    root = tmp_path / "storage"
    root.mkdir()
    from pathlib import Path

    monkeypatch.setattr(storage, "root", Path(root).resolve())

    photos = [await _asset(db_session, test_project, f"p{i}.png",
                           MediaType.IMAGE) for i in range(6)]
    audio = await _asset(db_session, test_project, "beat.wav",
                         MediaType.AUDIO, duration=16.0)
    audio_file = root / audio.storage_key
    audio_file.parent.mkdir(parents=True, exist_ok=True)
    _click_track(audio_file, bpm=120.0, seconds=16.0)
    # Storage get_path must resolve inside the patched root.
    assert str(audio_file) == storage.get_path(audio.storage_key)

    resp = await client.post(
        f"{BASE}/catalog/ig-beat-sync-reel-fast/apply",
        headers=auth_headers,
        json={"project_id": str(test_project.id),
              "media_asset_ids": [str(p.id) for p in photos],
              "audio_asset_id": str(audio.id)})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    tl = body["timeline"]
    beat = tl["metadata"]["director"]["beat_sync"]
    assert beat["bpm"] == pytest.approx(120.0, abs=3.0)
    clips = tl["tracks"][0]["clips"]
    # Hard cuts, internal boundaries on detected beats (40 ms).
    assert all("transition" not in c["properties"] for c in clips)
    for clip in clips[1:]:
        start = clip["timeline_start"]
        assert min(abs(start - b) for b in beat["beats"]) < 0.04
    # User audio track present, labelled as upload.
    audio_tracks = [t for t in tl["tracks"] if t["type"] == "audio"
                    and t["clips"]
                    and t["clips"][0]["properties"].get("source")
                    == "user_upload"]
    assert audio_tracks
    # Slot text still exactly on segment boundaries after snapping.
    layers = sorted(tl["graphics_layers"], key=lambda g: g["start_time"])
    for layer, clip in zip(layers, clips):
        assert layer["start_time"] == clip["timeline_start"]
        assert layer["end_time"] == pytest.approx(
            clip["timeline_start"] + clip["timeline_duration"])
