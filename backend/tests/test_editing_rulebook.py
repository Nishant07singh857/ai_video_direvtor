"""Pro editing rulebook: decision-rule + wiring + compiler tests."""
import sys
import uuid
from pathlib import Path

import pytest

from app.models.media import MediaAsset, MediaStatus, MediaType
from app.services import editing_rulebook as rb
from app.services.template_catalog_service import build_catalog

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


# --------------------------------------------------------------- pure rules
def test_hook_phases_timing():
    phases = rb.hook_plan(15)
    assert [p["phase"] for p in phases] == [
        "strongest_visual", "context", "promise"]
    assert [(p["start"], p["end"]) for p in phases] == [
        (0.0, 0.5), (0.5, 1.5), (1.5, 3.0)]
    assert all(p["transition"] == "hard_cut" for p in phases)


def test_pacing_curve_shape_and_total():
    durs = rb.pacing_durations(10, 30.0, "general")
    assert abs(sum(durs) - 30.0) < 0.01
    assert durs[0] < durs[3]            # rapid open < settle
    assert max(durs) == durs[8] or durs[7] >= durs[5]  # held beat late
    assert durs[-1] < durs[-2]          # snap ending
    kids = rb.pacing_durations(8, 24.0, "kids")
    assert all(d <= 5.0 for d in kids)  # kids visual change cap 3-5s


def test_transition_decisions():
    hook = rb.transition_for(0, 8, role="hook", next_role="context",
                             genre="travel", timeline_time=0.0)
    assert hook["type"] == "hard_cut" and hook["duration"] <= 0.04
    climax = rb.transition_for(5, 8, role="scene", next_role="climax",
                               genre="kids", timeline_time=10.0)
    assert climax["type"] == "zoom_in"
    assert 8 / 30 <= climax["duration"] <= 12 / 30
    assert climax["zoom"] == {"from": 1.0, "to": 1.3, "frames": 10}
    end = rb.transition_for(6, 8, role="climax", next_role="resolution",
                            genre="kids", timeline_time=12.0)
    assert end["type"] == "fade"
    match = rb.transition_for(4, 8, genre="travel", timeline_time=9.0,
                              match_cut=True)
    assert match["type"] == "hard_cut"
    travel = rb.transition_for(4, 8, genre="travel", timeline_time=9.0)
    assert travel["type"] in ("dissolve", "fade", "perspective_zoom")


def test_cut_timing_and_match_score():
    out = rb.adjust_cut_point(5.0, motion_end=5.1, downbeats=[4.9, 6.0])
    assert out["cut"] == 4.9  # before motion end, nudged to downbeat
    far = rb.adjust_cut_point(5.0, downbeats=[7.0])
    assert far["cut"] == 5.0  # har beat par nahi
    assert rb.match_cut_score("monto jungle tree", "monto tree river") >= 0.5
    assert rb.match_cut_score("monto jungle", "shop price") == 0.0


def test_audio_plan_duck_bpm_silence_envelope():
    plan = rb.audio_plan("kids", has_voice=True, total_seconds=20,
                         climax_time=15.0)
    assert plan["music_bpm_range"] == [110, 130]
    assert plan["duck_db"] == 14.0
    assert abs(plan["music_gain_under_voice"] - 0.1995) < 0.001
    assert plan["silence_before_climax"] == {
        "start": 14.6, "end": 15.0, "music_gain": 0.02}
    calm = rb.audio_plan("calm", has_voice=True)
    assert calm["music_bpm_range"] == [70, 95]
    env = rb.music_volume_envelope(plan, 20.0, [(2.0, 8.0)])
    gains = {p["time"]: p["gain"] for p in env}
    assert gains[1.85] == plan["music_gain_under_voice"]  # ducked
    assert gains[8.3] == 0.45                              # swell gap
    assert gains[14.6] == 0.02                             # silence drop
    assert rb.jl_cut_for("scene", "scene", "kids")["kind"] == "j_cut"
    assert rb.jl_cut_for("scene", "resolution", "kids")["kind"] == "l_cut"
    assert rb.jl_cut_for("scene", "scene", "calm")["kind"] == "l_cut"


def test_sfx_plan_timing_and_one_per_idea():
    cues = rb.sfx_plan([3.0, 6.0, 9.0], text_times=[0.0],
                       reveal_time=9.0, genre="kids", total_seconds=12)
    by_kind = {}
    for c in cues:
        by_kind.setdefault(c["kind"], []).append(c)
        assert c["synthesized"] is True and c["source"] == "numpy_synth"
    assert by_kind["impact"][0]["start"] == 9.0
    riser = by_kind["riser"][0]
    assert riser["start"] + riser["duration"] == pytest.approx(9.0)
    assert by_kind["pop"][0]["start"] == 0.0
    whoosh_peaks = [c["peak_time"] for c in by_kind["whoosh"]]
    assert 2.9 in whoosh_peaks  # peak cut se 0.1s pehle
    peaks = sorted(c["peak_time"] for c in cues
                   if c["kind"] != "riser")
    assert all(b - a >= 0.8 for a, b in zip(peaks, peaks[1:]))
    low = rb.sfx_plan([3.0, 6.0], genre="travel", total_seconds=10)
    assert not any(c["kind"] == "whoosh" for c in low)


def test_synthesized_sfx_wav_labelled_and_audible():
    import io
    import wave

    import numpy as np
    for kind in rb.SFX_KINDS:
        data = rb.sfx_wav_bytes(kind)
        with wave.open(io.BytesIO(data)) as wav:
            assert wav.getframerate() == 48000
            frames = wav.readframes(wav.getnframes())
        samples = np.frombuffer(frames, dtype="<i2")
        assert len(samples) == int(rb.SFX_DURATIONS[kind] * 48000)
        assert np.max(np.abs(samples)) > 10000  # asal awaaz, silence nahi
    with pytest.raises(ValueError):
        rb.synthesize_sfx("library-boom")


def test_text_captions_cover_genres():
    kids = rb.text_plan("Monto Ne Kiya Bada Dhamaka Aaj", genre="kids",
                        role="hook")
    assert len(kids["text"].split()) <= 4
    assert kids["font_size"] >= 80
    assert kids["animation"] == {"type": "pop", "duration": 0.25}
    calm = rb.text_plan("Sukoon bhara pal", genre="calm", role="scene")
    assert calm["animation"] == {"type": "fade", "duration": 0.5}
    assert rb.caption_chunks("ek do teen chaar paanch chhe", "kids") == [
        "ek do teen chaar", "paanch chhe"]
    assert rb.genre_for("kids") == "kids"
    assert rb.genre_for("business", "travel") == "business"
    assert rb.genre_for(None, "travel") == "travel"
    assert rb.speed_ramp_for("climax", "kids")["mid"] == 3.0
    assert rb.speed_ramp_for("scene", "kids") is None
    assert rb.speed_ramp_for("climax", "business") is None
    assert rb.punch_in_for(0, genre="travel", role="hook")["to"] == 1.25
    cover = rb.cover_frame_plan(
        [{"id": "a", "timeline_start": 0, "timeline_duration": 1,
          "source_start": 2, "source": {"media_asset_id": "m1"},
          "properties": {"role": "hook"}},
         {"id": "b", "timeline_start": 10, "timeline_duration": 3,
          "source_start": 5, "source": {"media_asset_id": "m2"},
          "properties": {"role": "climax"}}],
        title="Monto Ka Dhamaka Aaj")
    assert cover["clip_id"] == "b"
    assert cover["hook_text"] == "Monto Ka Dhamaka"


def test_catalog_templates_carry_rulebook():
    catalog = build_catalog()
    kids = next(t for t in catalog if t["slug"] == "kids-3d-kahani-reel-3d")
    assert kids["genre"] == "kids"
    assert kids["music_bpm_range"] == [110, 130]
    assert kids["duck_db"] == 14.0
    assert kids["cover_frame"]["hook_text"]
    durs = [s["duration"] for s in kids["slots"]]
    assert len(set(durs)) > 1  # pacing curve, barabar slots nahi
    overlap = sum(s["transition"]["duration"] for s in kids["slots"])
    assert abs(sum(durs) - overlap - kids["duration_seconds"]) < 0.01
    assert kids["slots"][0]["transition"]["type"] == "hard_cut"
    assert all(s["text_plan"]["animation"]["type"] in ("pop", "fade")
               for s in kids["slots"])
    biz = next(t for t in catalog if t["group"] == "business")
    assert biz["genre"] == "business"
    travel = next(t for t in catalog if t["group"] == "travel")
    assert travel["genre"] == "travel"
    assert travel["music_bpm_range"][0] >= 70


# ------------------------------------------------------------- compiler
def _clip(cid, track, start, dur, props, track_index=0, src_dur=None):
    from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip
    return ResolvedClip(
        clip_id=cid, track_type=track, source_path=f"{cid}.mp4",
        source_start=0, source_end=src_dur or dur,
        source_duration=src_dur or dur, timeline_start=start,
        timeline_end=start + dur, timeline_duration=dur,
        sequence_order=0, properties=props, track_index=track_index)


def test_compiler_rulebook_filters():
    from video_engine.rendering.timeline_to_ffmpeg import (
        TRANSITION_MAP, TimelineCompiler,
    )
    assert TRANSITION_MAP["hard_cut"] == "fade"
    video = _clip("v1", "video", 0, 4, {
        "punch_in": {"from": 1.0, "to": 1.18, "seconds": 0.35},
        "speed_ramp": {"start": 0.5, "mid": 3.0, "end": 0.7,
                       "segments": [0.3, 0.4, 0.3]},
        "transition": {"type": "hard_cut", "duration": 0.033}}, src_dur=3.44)
    video2 = _clip("v2", "video", 4, 3, {})
    voice = _clip("a1", "audio", 0, 7, {"role": "primary"}, track_index=1)
    music = _clip("a2", "audio", 0, 7, {
        "role": "background_music", "volume": 1.0,
        "volume_envelope": [{"time": 0, "gain": 0.45},
                            {"time": 1, "gain": 0.2},
                            {"time": 6, "gain": 0.02}]}, track_index=1)
    sfx = _clip("a3", "audio", 3.9, 0.6, {"role": "sfx"}, track_index=2)
    result = TimelineCompiler().compile(
        {"total_duration": 7,
         "audio_settings": {"ducking": True, "normalize": False},
         "graphics_layers": [{
             "layer_type": "text", "content": "Dhamaka", "start_time": 0,
             "duration": 2, "font_size": 84, "position_x": 0.5,
             "position_y": 0.16,
             "animation": {"type": "pop", "duration": 0.25}}]},
        [video, video2, voice, music, sfx],
        {"width": 360, "height": 640, "fps": 30})
    graph = result.ffmpeg_inputs.filter_complex
    assert "eval=frame" in graph and "crop=360:640" in graph  # punch-in
    assert "setpts='(if(lt(T," in graph                        # speed ramp
    assert "xfade=transition=fade:duration=0.033" in graph     # hard cut
    assert "volume='if(lt(t,1),0.45" in graph                  # envelope
    assert "sidechaincompress" not in graph  # envelope = no double duck
    assert "sfx_audio" in graph                                # sfx stream
    # Text pop = alpha ramp at final size (animated fontsize expr
    # segfaults ffmpeg 6.1 drawtext in CI).
    assert "fontsize=84" in graph
    assert "alpha='if(lt(t,0.25)" in graph


# ------------------------------------------------------------ API wiring
async def _asset(db, project, name, media_type=MediaType.VIDEO,
                 duration=20.0, audio=True):
    asset = MediaAsset(
        id=uuid.uuid4(), project_id=project.id, original_filename=name,
        storage_key=f"media/{uuid.uuid4()}-{name}",
        media_type=media_type,
        mime_type="video/mp4" if media_type == MediaType.VIDEO
        else "audio/mpeg",
        file_size=1000, checksum="x" * 64, duration=duration,
        width=1080, height=1920, fps=30,
        audio_codec="aac" if audio and media_type == MediaType.VIDEO
        else None,
        status=MediaStatus.READY)
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


@pytest.mark.asyncio
async def test_auto_editor_rulebook_timeline_decisions(
        client, auth_headers, db_session, test_project):
    assets = [await _asset(db_session, test_project, f"monto-{i}.mp4")
              for i in range(4)]
    music = await _asset(db_session, test_project, "bgm.mp3",
                         MediaType.AUDIO, duration=30.0)
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "baccho ki kahani, Monto jungle me, "
                             "15 second vertical reel, music lagao, "
                             "title \"Monto Ka Dhamaka\"",
              "media_asset_ids": [str(a.id) for a in assets]
              + [str(music.id)],
              "render": "none"})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["genre"] == "kids"
    clips = data["timeline"]["tracks"][0]["clips"]
    # Hook phases: 0.5 / 1.0 / 1.5 hard cuts.
    assert [c["properties"]["role"] for c in clips[:3]] == [
        "hook", "context", "promise"]
    assert [round(c["timeline_duration"], 2) for c in clips[:3]] == [
        0.5, 1.0, 1.5]
    assert clips[0]["properties"]["transition"]["type"] == "hard_cut"
    assert clips[0]["properties"]["punch_in"]["to"] == 1.25
    assert clips[0]["properties"]["color_grading"]["saturation"] == 1.4
    roles = [c["properties"]["role"] for c in clips]
    assert "climax" in roles and roles[-1] == "resolution"
    climax = clips[roles.index("climax")]
    assert climax["properties"].get("speed_ramp", {}).get("mid") == 3.0
    # Audio: J-cut lead, music envelope duck, synthesized SFX clips.
    audio = data["timeline"]["tracks"][1]["clips"]
    assert any(c["properties"].get("jl_cut_in", {}).get("kind") == "j_cut"
               for c in audio)
    assert any(c["properties"].get("jl_cut_out", {}).get("kind") == "l_cut"
               for c in audio)
    music_clip = next(c for c in audio
                      if c["properties"]["role"] == "background_music")
    assert music_clip["properties"]["duck_db"] == 14.0
    assert music_clip["properties"]["music_bpm_range"] == [110, 130]
    assert music_clip["properties"]["volume_envelope"]
    sfx = [c for c in audio if c["properties"]["role"] == "sfx"]
    assert sfx and all(c["properties"]["synthesized"] for c in sfx)
    assert all("synth-" in c["source"]["storage_key"] for c in sfx)
    assert data["sfx_cues"] and data["cover_frame"]["clip_id"]
    assert data["audio_plan"]["silence_before_climax"]
    # Text pop, kids bade shabd.
    graphics = data["timeline"]["graphics_layers"]
    assert graphics and graphics[0]["animation"]["type"] in (
        "pop", "bounce")  # animation default ON mazedaar pattern
    assert graphics[0]["font_size"] >= 80
    assert any("Rulebook hook" in e for e in data["explanations"])
    assert any("synthesized SFX" in e for e in data["explanations"])


@pytest.mark.asyncio
async def test_capabilities_expose_rulebook(client, auth_headers):
    resp = await client.get("/api/v1/auto-editor/capabilities",
                            headers=auth_headers)
    assert resp.status_code == 200
    book = resp.json()["editing_rulebook"]
    assert book["sfx"]["synthesized"] is True
    assert book["duck_db"] == 14.0
    assert book["hook_phases"][0]["end"] == 0.5
