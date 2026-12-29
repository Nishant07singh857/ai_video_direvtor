"""Phase 4 completeness: dedicated runtime tests for route groups that only
had static-contract coverage (smart_cut, voice_dubbing, chapters,
script_to_video, motion_tracking, title_cards, content_calendar, plugins,
thumbnail), plus CommentPanel's collaboration comments API, Gen CC
(subtitle generation) failure surfacing, and the story<->screenplay link.

Real ffmpeg media is generated per test; failures must be explicit errors,
never fake success.
"""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import uuid
from datetime import datetime, timedelta

import pytest

from app.core.config import settings
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.services.storage import get_storage_service

pytestmark = pytest.mark.asyncio

API = "/api/v1"


def _ffmpeg(args: list[str]) -> None:
    proc = subprocess.run(["ffmpeg", "-y", *args], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-500:]


async def _make_asset(db_session, project, tmp_path, kind="video") -> MediaAsset:
    """Real media on disk: 6s video, red->blue scene change at 3s,
    sine tone with a 2s silence gap (2s-4s). kind: video|audio|corrupt."""
    asset_id = uuid.uuid4()
    if kind == "video":
        local = tmp_path / f"{asset_id}.mp4"
        _ffmpeg([
            "-f", "lavfi", "-i", "color=c=red:s=320x240:d=3:r=10",
            "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=3:r=10",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:d=6",
            "-filter_complex",
            "[0][1]concat=n=2:v=1:a=0[v];[2]volume=enable='between(t,2,4)':volume=0[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(local),
        ])
        ext, mime, mtype = "mp4", "video/mp4", MediaType.VIDEO
    elif kind == "audio":
        local = tmp_path / f"{asset_id}.wav"
        _ffmpeg(["-f", "lavfi", "-i", "sine=frequency=880:sample_rate=44100:d=3",
                 "-c:a", "pcm_s16le", str(local)])
        ext, mime, mtype = "wav", "audio/wav", MediaType.AUDIO
    else:
        local = tmp_path / f"{asset_id}.mp4"
        local.write_bytes(b"this is not a video file at all" * 10)
        ext, mime, mtype = "mp4", "video/mp4", MediaType.VIDEO
    data = local.read_bytes()
    storage_key = f"projects/{project.id}/{asset_id}.{ext}"
    get_storage_service().save(storage_key, io.BytesIO(data))
    asset = MediaAsset(
        id=asset_id, project_id=project.id, original_filename=local.name,
        storage_key=storage_key, media_type=mtype, mime_type=mime,
        file_size=len(data), checksum=hashlib.sha256(data).hexdigest(),
        duration=6.0, status=MediaStatus.READY,
    )
    db_session.add(asset)
    await db_session.commit()
    await db_session.refresh(asset)
    return asset


async def _second_user(client, db_session):
    from app.core.security import get_password_hash
    from app.models import User

    user = User(email=f"other-{uuid.uuid4().hex[:8]}@example.com",
                hashed_password=get_password_hash("otherpassword"),
                full_name="Other User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    resp = await client.post(f"{API}/auth/login",
                             data={"username": user.email, "password": "otherpassword"})
    assert resp.status_code == 200, resp.text
    client.cookies.clear()
    return user, {"Authorization": f"Bearer {resp.json()['access_token']}"}


# ---------------------------------------------------------------- auth gate

async def test_all_phase4_route_groups_require_auth(client):
    calls = [
        ("post", f"{API}/smart-cut/analyze", {"media_id": str(uuid.uuid4())}),
        ("post", f"{API}/smart-cut/silence", {"media_id": str(uuid.uuid4())}),
        ("post", f"{API}/smart-cut/scenes", {"media_id": str(uuid.uuid4())}),
        ("post", f"{API}/voice-dubbing/replace", {}),
        ("post", f"{API}/voice-dubbing/extract", {}),
        ("post", f"{API}/voice-dubbing/mute", {}),
        ("post", f"{API}/chapters/from-transcript", {"segments": []}),
        ("post", f"{API}/chapters/from-scenes", {}),
        ("post", f"{API}/chapters/format-description", {"chapters": []}),
        ("post", f"{API}/script-to-video/parse", {"script_text": "hello world scene"}),
        ("post", f"{API}/script-to-video/suggest-broll", {"script_text": "hello world scene"}),
        ("post", f"{API}/motion-tracking/detect", {}),
        ("post", f"{API}/motion-tracking/crop-track", {}),
        ("post", f"{API}/motion-tracking/stabilize-filter", {}),
        ("post", f"{API}/motion-tracking/intensity", {}),
        ("get", f"{API}/title-cards/styles", None),
        ("post", f"{API}/title-cards/generate", {"text": "Hi"}),
        ("post", f"{API}/title-cards/drawtext-filter", {"text": "Hi"}),
        ("get", f"{API}/content-calendar/entries", None),
        ("post", f"{API}/content-calendar/entries",
         {"project_id": str(uuid.uuid4()), "title": "x", "scheduled_date": "2030-01-01T10:00:00"}),
        ("get", f"{API}/content-calendar/upcoming", None),
        ("get", f"{API}/content-calendar/platforms", None),
        ("get", f"{API}/plugins/list", None),
        ("post", f"{API}/plugins/load/sample_watermark", None),
        ("post", f"{API}/plugins/hook/on_export_start", None),
        ("post", f"{API}/thumbnail/extract-frame", {}),
        ("post", f"{API}/thumbnail/best-frames", {}),
        ("post", f"{API}/thumbnail/add-text-overlay", {"image_path": "x.jpg", "title": "t"}),
        ("get", f"{API}/collaboration/projects/{uuid.uuid4()}/comments", None),
        ("post", f"{API}/analysis/generate-subtitles/{uuid.uuid4()}", None),
        ("post", f"{API}/projects/{uuid.uuid4()}/ai-director/to-screenplay", {}),
        ("post", f"{API}/projects/{uuid.uuid4()}/ai-director/screenplay-to-timeline",
         {"screenplay_id": str(uuid.uuid4())}),
    ]
    for method, url, body in calls:
        resp = await getattr(client, method)(url, json=body) if body is not None \
            else await getattr(client, method)(url)
        assert resp.status_code == 401, f"{method} {url} -> {resp.status_code} {resp.text[:200]}"


# ---------------------------------------------------------------- smart cut

async def test_smart_cut_real_silence_and_scenes(client, auth_headers, db_session, test_project, tmp_path):
    asset = await _make_asset(db_session, test_project, tmp_path)
    resp = await client.post(f"{API}/smart-cut/silence",
                             json={"media_id": str(asset.id), "noise_db": -40,
                                   "silence_min_duration": 0.5}, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    regions = resp.json()["silence_regions"]
    assert any(1.5 <= r["start"] <= 2.5 and r["duration"] >= 1.0 for r in regions), regions

    resp = await client.post(f"{API}/smart-cut/analyze",
                             json={"media_id": str(asset.id), "scene_threshold": 0.1},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["silence_regions"] and isinstance(body["scene_changes"], list)
    assert body["suggested_cut_times"] == sorted(body["suggested_cut_times"])

    resp = await client.post(f"{API}/smart-cut/scenes",
                             json={"media_id": str(asset.id), "scene_threshold": 0.1},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert isinstance(resp.json()["scene_changes"], list)


async def test_smart_cut_honest_errors_and_ownership(client, auth_headers, db_session, test_project, tmp_path):
    corrupt = await _make_asset(db_session, test_project, tmp_path, kind="corrupt")
    resp = await client.post(f"{API}/smart-cut/silence",
                             json={"media_id": str(corrupt.id)}, headers=auth_headers)
    assert resp.status_code == 422 and "failed" in resp.json()["detail"].lower()

    asset = await _make_asset(db_session, test_project, tmp_path)
    _, other_headers = await _second_user(client, db_session)
    resp = await client.post(f"{API}/smart-cut/analyze",
                             json={"media_id": str(asset.id)}, headers=other_headers)
    assert resp.status_code == 404
    resp = await client.post(f"{API}/smart-cut/analyze",
                             json={"media_id": str(asset.id), "noise_db": 10},
                             headers=auth_headers)
    assert resp.status_code == 422  # out-of-range threshold rejected, not clamped silently
    resp = await client.post(f"{API}/smart-cut/analyze",
                             json={"media_id": "not-a-uuid"}, headers=auth_headers)
    assert resp.status_code == 400


# ---------------------------------------------------------------- voice dubbing

async def test_voice_dubbing_real_extract_mute_replace(client, auth_headers, db_session, test_project, tmp_path):
    video = await _make_asset(db_session, test_project, tmp_path)
    audio = await _make_asset(db_session, test_project, tmp_path, kind="audio")

    resp = await client.post(f"{API}/voice-dubbing/extract",
                             json={"media_id": str(video.id)}, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    out = resp.json()["output_path"]
    assert os.path.isfile(out) and os.path.getsize(out) > 0

    resp = await client.post(f"{API}/voice-dubbing/mute",
                             json={"media_id": str(video.id)}, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    probe = subprocess.run(
        ["ffprobe", "-v", "quiet", "-select_streams", "a", "-show_entries",
         "stream=codec_type", "-of", "csv=p=0", resp.json()["output_path"]],
        capture_output=True, text=True)
    assert "audio" not in probe.stdout

    resp = await client.post(f"{API}/voice-dubbing/replace",
                             json={"media_id": str(video.id),
                                   "audio_media_id": str(audio.id),
                                   "keep_original_volume": 0.5},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert os.path.getsize(resp.json()["output_path"]) > 0


async def test_voice_dubbing_output_path_escape_and_ownership(client, auth_headers, db_session, test_project, tmp_path):
    video = await _make_asset(db_session, test_project, tmp_path)
    evil = tmp_path / "evil-overwrite.mp4"
    resp = await client.post(f"{API}/voice-dubbing/mute",
                             json={"media_id": str(video.id), "output_path": str(evil)},
                             headers=auth_headers)
    assert resp.status_code == 400, resp.text
    assert not evil.exists()

    _, other_headers = await _second_user(client, db_session)
    resp = await client.post(f"{API}/voice-dubbing/extract",
                             json={"media_id": str(video.id)}, headers=other_headers)
    assert resp.status_code == 404

    corrupt = await _make_asset(db_session, test_project, tmp_path, kind="corrupt")
    resp = await client.post(f"{API}/voice-dubbing/extract",
                             json={"media_id": str(corrupt.id)}, headers=auth_headers)
    assert resp.status_code == 500 and resp.json()["detail"]


# ---------------------------------------------------------------- chapters

async def test_chapters_from_transcript_scenes_and_format(client, auth_headers):
    segments = [
        {"start_time": 0, "end_time": 10, "text": "Welcome to the show. Today we cook."},
        {"start_time": 30, "end_time": 40, "text": "Still the intro part here."},
        {"start_time": 75, "end_time": 85, "text": "Now the main recipe begins."},
        {"start_time": 150, "end_time": 160, "text": "Finally the conclusion and thanks."},
    ]
    resp = await client.post(f"{API}/chapters/from-transcript",
                             json={"segments": segments, "min_chapter_duration": 30},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    chapters = resp.json()["chapters"]
    assert resp.json()["count"] == len(chapters) >= 2
    assert chapters[0]["time"] == 0 and chapters[0]["time_str"] == "0:00"

    resp = await client.post(f"{API}/chapters/format-description",
                             json={"chapters": chapters, "prefix": "My video"},
                             headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["description"].startswith("My video\n\n0:00 ")

    resp = await client.post(f"{API}/chapters/from-scenes",
                             json={"scene_changes": [{"time": 45}, {"time": 100}],
                                   "min_chapter_duration": 30},
                             headers=auth_headers)
    assert resp.status_code == 200
    assert [c["time"] for c in resp.json()["chapters"]] == [0, 45, 100]


async def test_chapters_honest_empty_and_bad_input(client, auth_headers):
    resp = await client.post(f"{API}/chapters/from-transcript",
                             json={"segments": []}, headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json() == {"chapters": [], "count": 0}  # no fabricated Introduction

    resp = await client.post(f"{API}/chapters/format-description",
                             json={"chapters": [{"nope": 1}]}, headers=auth_headers)
    assert resp.status_code == 400

    resp = await client.post(f"{API}/chapters/from-transcript",
                             json={"segments": [{"start_time": -5, "end_time": 1, "text": "x"}]},
                             headers=auth_headers)
    assert resp.status_code == 422


# ---------------------------------------------------------------- script to video

async def test_script_to_video_parse_and_broll(client, auth_headers):
    script = (
        '1. Wide establishing shot of the village at dawn. "Wake up!"\n'
        "2. Close-up of hands kneading dough, don't rush it.\n"
        "3. Aerial drone shot over the river (music swells)"
    )
    resp = await client.post(f"{API}/script-to-video/parse",
                             json={"script_text": script, "fps": 30}, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["segments"]) == 3
    assert body["segments"][0]["shot_type"] == "wide"
    assert body["segments"][0]["dialogue"] == ["Wake up!"]
    # contraction apostrophe must not become dialogue
    assert body["segments"][1]["dialogue"] == []
    timeline = body["timeline"]
    assert timeline["segment_count"] == 3
    assert abs(timeline["total_duration"]
               - sum(s["estimated_duration"] for s in body["segments"])) < 0.01
    assert all(t["needs_media"] for t in timeline["tracks"])

    resp = await client.post(f"{API}/script-to-video/suggest-broll",
                             json={"script_text": script}, headers=auth_headers)
    assert resp.status_code == 200
    assert len(resp.json()["suggestions"]) == 3


async def test_script_to_video_unparseable_is_400(client, auth_headers):
    for route in ("parse", "suggest-broll"):
        resp = await client.post(f"{API}/script-to-video/{route}",
                                 json={"script_text": "            "}, headers=auth_headers)
        assert resp.status_code == 400, route


# ---------------------------------------------------------------- motion tracking

async def test_motion_tracking_real_analysis(client, auth_headers, db_session, test_project, tmp_path):
    asset = await _make_asset(db_session, test_project, tmp_path)
    resp = await client.post(f"{API}/motion-tracking/detect",
                             json={"media_id": str(asset.id), "sensitivity": 0.1},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    regions = resp.json()["motion_regions"]
    assert any(abs(r["time"] - 3.0) < 0.6 for r in regions), regions  # red->blue cut

    resp = await client.post(f"{API}/motion-tracking/crop-track",
                             json={"media_id": str(asset.id), "duration": 3},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["crop"]["w"] == 320 and resp.json()["crop"]["h"] == 240

    resp = await client.post(f"{API}/motion-tracking/intensity",
                             json={"media_id": str(asset.id)}, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["total_frames"] > 0
    assert 0.0 <= resp.json()["motion_ratio"] <= 1.0

    resp = await client.post(f"{API}/motion-tracking/stabilize-filter",
                             json={"shakiness": 5, "accuracy": 15, "smoothing": 10},
                             headers=auth_headers)
    assert resp.status_code == 200
    assert "vidstabdetect" in resp.json()["analysis_filter"]
    assert "vidstabtransform" in resp.json()["transform_filter"]


async def test_motion_tracking_corrupt_and_ownership(client, auth_headers, db_session, test_project, tmp_path):
    corrupt = await _make_asset(db_session, test_project, tmp_path, kind="corrupt")
    for route in ("detect", "crop-track", "intensity"):
        resp = await client.post(f"{API}/motion-tracking/{route}",
                                 json={"media_id": str(corrupt.id)}, headers=auth_headers)
        assert resp.status_code == 422, f"{route}: {resp.status_code} {resp.text[:200]}"

    asset = await _make_asset(db_session, test_project, tmp_path)
    _, other_headers = await _second_user(client, db_session)
    resp = await client.post(f"{API}/motion-tracking/detect",
                             json={"media_id": str(asset.id)}, headers=other_headers)
    assert resp.status_code == 404


# ---------------------------------------------------------------- title cards

async def test_title_cards_generate_on_linux_and_styles(client, auth_headers):
    resp = await client.get(f"{API}/title-cards/styles", headers=auth_headers)
    assert resp.status_code == 200
    names = {s["name"] for s in resp.json()["styles"]}
    assert {"minimal", "cinematic", "bold", "lower_third"} <= names

    resp = await client.post(f"{API}/title-cards/generate",
                             json={"text": "Hello: World", "style": "bold",
                                   "width": 320, "height": 240, "duration": 1},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    out = resp.json()["output_path"]
    assert os.path.isfile(out) and os.path.getsize(out) > 0

    resp = await client.post(f"{API}/title-cards/drawtext-filter",
                             json={"text": "Hi: there", "style": "minimal",
                                   "fade_in": 0.5, "fade_out": 0.5},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    filt = resp.json()["filter"]
    assert "drawtext=" in filt and "alpha=" in filt and "C:" not in filt


async def test_title_cards_unknown_style_and_filter_injection(client, auth_headers):
    resp = await client.post(f"{API}/title-cards/generate",
                             json={"text": "Hi", "style": "nope"}, headers=auth_headers)
    assert resp.status_code == 400
    resp = await client.post(f"{API}/title-cards/drawtext-filter",
                             json={"text": "Hi", "style": "nope"}, headers=auth_headers)
    assert resp.status_code == 400
    resp = await client.post(f"{API}/title-cards/drawtext-filter",
                             json={"text": "Hi", "x": "0:fontcolor=red"}, headers=auth_headers)
    assert resp.status_code == 400


# ---------------------------------------------------------------- content calendar

async def test_content_calendar_crud_and_upcoming(client, auth_headers, test_project):
    when = (datetime.utcnow() + timedelta(days=2)).isoformat()
    resp = await client.post(f"{API}/content-calendar/entries",
                             json={"project_id": str(test_project.id), "title": "Launch",
                                   "platform": "youtube", "scheduled_date": when,
                                   "tags": ["a"]},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    entry = resp.json()
    assert entry["status"] == "draft" and entry["title"] == "Launch"

    resp = await client.get(f"{API}/content-calendar/entries",
                            params={"project_id": str(test_project.id)}, headers=auth_headers)
    assert [e["id"] for e in resp.json()["entries"]] == [entry["id"]]

    resp = await client.get(f"{API}/content-calendar/upcoming",
                            params={"days": 7}, headers=auth_headers)
    assert entry["id"] in [e["id"] for e in resp.json()["entries"]]

    resp = await client.patch(f"{API}/content-calendar/entries/{entry['id']}",
                              json={"status": "scheduled"}, headers=auth_headers)
    assert resp.status_code == 200 and resp.json()["status"] == "scheduled"

    resp = await client.get(f"{API}/content-calendar/platforms", headers=auth_headers)
    assert "youtube" in resp.json()["platforms"]

    resp = await client.delete(f"{API}/content-calendar/entries/{entry['id']}",
                               headers=auth_headers)
    assert resp.status_code == 200
    resp = await client.get(f"{API}/content-calendar/entries/{entry['id']}",
                            headers=auth_headers)
    assert resp.status_code == 404


async def test_content_calendar_ownership_and_validation(client, auth_headers, db_session, test_project):
    when = (datetime.utcnow() + timedelta(days=1)).isoformat()
    resp = await client.post(f"{API}/content-calendar/entries",
                             json={"project_id": str(test_project.id), "title": "Mine",
                                   "scheduled_date": when}, headers=auth_headers)
    entry_id = resp.json()["id"]

    _, other_headers = await _second_user(client, db_session)
    resp = await client.get(f"{API}/content-calendar/entries", headers=other_headers)
    assert entry_id not in [e["id"] for e in resp.json()["entries"]]
    resp = await client.get(f"{API}/content-calendar/upcoming", headers=other_headers)
    assert entry_id not in [e["id"] for e in resp.json()["entries"]]
    for method, body in (("get", None), ("patch", {"title": "hacked"}), ("delete", None)):
        resp = await getattr(client, method)(
            f"{API}/content-calendar/entries/{entry_id}",
            **({"json": body} if body else {}), headers=other_headers)
        assert resp.status_code == 404, method
    # cannot create an entry on someone else's project
    resp = await client.post(f"{API}/content-calendar/entries",
                             json={"project_id": str(test_project.id), "title": "x",
                                   "scheduled_date": when}, headers=other_headers)
    assert resp.status_code == 404

    for bad in ({"platform": "myspace"}, {"scheduled_date": "not-a-date"}):
        payload = {"project_id": str(test_project.id), "title": "x", "scheduled_date": when, **bad}
        resp = await client.post(f"{API}/content-calendar/entries",
                                 json=payload, headers=auth_headers)
        assert resp.status_code == 400, bad
    resp = await client.patch(f"{API}/content-calendar/entries/{entry_id}",
                              json={"status": "bogus"}, headers=auth_headers)
    assert resp.status_code == 400
    await client.delete(f"{API}/content-calendar/entries/{entry_id}", headers=auth_headers)


# ---------------------------------------------------------------- plugins

async def _make_superuser(db_session, user):
    user.is_superuser = True
    await db_session.commit()
    await db_session.refresh(user)


async def test_plugins_lifecycle_and_hook(client, auth_headers, db_session, test_user):
    # list stays authenticated-only; hook execution runs plugin code and
    # is superuser-only like load/unload/enable/disable (403 pre-promotion).
    resp = await client.get(f"{API}/plugins/list", headers=auth_headers)
    assert resp.status_code == 200
    resp = await client.post(f"{API}/plugins/hook/on_export_start", headers=auth_headers)
    assert resp.status_code == 403
    for action in ("load", "unload", "enable", "disable"):
        resp = await client.post(f"{API}/plugins/{action}/sample_watermark",
                                 headers=auth_headers)
        assert resp.status_code == 403, action
    await _make_superuser(db_session, test_user)
    try:
        resp = await client.get(f"{API}/plugins/list", headers=auth_headers)
        assert resp.status_code == 200
        assert "sample_watermark" in resp.json()["available"]

        resp = await client.post(f"{API}/plugins/load/sample_watermark", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["name"] == "Sample Watermark" and resp.json()["enabled"] is True

        resp = await client.post(f"{API}/plugins/hook/on_export_start", headers=auth_headers)
        assert resp.status_code == 200
        results = resp.json()["results"]
        assert results and results[0]["result"]["position"] == "bottom-right"

        resp = await client.post(f"{API}/plugins/disable/sample_watermark", headers=auth_headers)
        assert resp.status_code == 200
        resp = await client.post(f"{API}/plugins/hook/on_export_start", headers=auth_headers)
        assert resp.json()["results"] == []

        resp = await client.post(f"{API}/plugins/enable/sample_watermark", headers=auth_headers)
        assert resp.status_code == 200
    finally:
        await client.post(f"{API}/plugins/unload/sample_watermark", headers=auth_headers)
    resp = await client.post(f"{API}/plugins/unload/sample_watermark", headers=auth_headers)
    assert resp.status_code == 404


async def test_plugins_traversal_and_unknown(client, auth_headers, db_session, test_user):
    await _make_superuser(db_session, test_user)
    for name in ("..%2F..%2Fbackend%2Fapp%2Fmain", "a.b", "a%20b"):
        resp = await client.post(f"{API}/plugins/load/{name}", headers=auth_headers)
        assert resp.status_code in (400, 404), (name, resp.status_code)
        assert resp.status_code != 200
    resp = await client.post(f"{API}/plugins/load/definitely_not_a_plugin", headers=auth_headers)
    assert resp.status_code == 404
    resp = await client.post(f"{API}/plugins/enable/definitely_not_a_plugin", headers=auth_headers)
    assert resp.status_code == 404
    resp = await client.post(f"{API}/plugins/hook/bad-hook!", headers=auth_headers)
    assert resp.status_code == 400


# ---------------------------------------------------------------- thumbnail

async def test_thumbnail_extract_best_and_overlay(client, auth_headers, db_session, test_project, tmp_path):
    asset = await _make_asset(db_session, test_project, tmp_path)
    resp = await client.post(f"{API}/thumbnail/extract-frame",
                             json={"media_id": str(asset.id), "timestamp": 1.0,
                                   "width": 320, "height": 240}, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    frame = resp.json()["output_path"]
    assert resp.json()["exists"] is True and os.path.getsize(frame) > 0

    resp = await client.post(f"{API}/thumbnail/best-frames",
                             json={"media_id": str(asset.id), "count": 3}, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["count"] >= 1
    assert all(os.path.isfile(f["path"]) for f in resp.json()["frames"])

    resp = await client.post(f"{API}/thumbnail/add-text-overlay",
                             json={"image_path": frame, "title": "Big: News",
                                   "subtitle": "watch now", "font_size": 32},
                             headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert os.path.getsize(resp.json()["output_path"]) > 0


async def test_thumbnail_honest_errors_and_ownership(client, auth_headers, db_session, test_project, tmp_path):
    asset = await _make_asset(db_session, test_project, tmp_path)
    resp = await client.post(f"{API}/thumbnail/extract-frame",
                             json={"media_id": str(asset.id), "timestamp": 999},
                             headers=auth_headers)
    assert resp.status_code >= 400 and resp.json()["detail"]

    corrupt = await _make_asset(db_session, test_project, tmp_path, kind="corrupt")
    resp = await client.post(f"{API}/thumbnail/best-frames",
                             json={"media_id": str(corrupt.id)}, headers=auth_headers)
    assert resp.status_code == 422

    _, other_headers = await _second_user(client, db_session)
    resp = await client.post(f"{API}/thumbnail/extract-frame",
                             json={"media_id": str(asset.id)}, headers=other_headers)
    assert resp.status_code == 404

    resp = await client.post(f"{API}/thumbnail/add-text-overlay",
                             json={"image_path": "/etc/passwd", "title": "x"},
                             headers=auth_headers)
    assert resp.status_code in (400, 403, 404)
    resp = await client.post(f"{API}/thumbnail/add-text-overlay",
                             json={"image_path": "whatever.jpg", "title": "x",
                                   "font_color": "white:box=1"}, headers=auth_headers)
    assert resp.status_code in (400, 403, 404)  # never reaches ffmpeg filter


# ---------------------------------------------------------------- CommentPanel API

async def test_comment_panel_api_crud(client, auth_headers, test_project):
    base = f"{API}/collaboration/projects/{test_project.id}/comments"
    resp = await client.post(base, json={"text": "Nice cut here", "timestamp_seconds": 3.5},
                             headers=auth_headers)
    assert resp.status_code == 201, resp.text
    comment = resp.json()
    assert comment["text"] == "Nice cut here" and comment["timestamp_seconds"] == 3.5
    assert comment["status"] == "pending" and comment["author"]

    resp = await client.get(base, headers=auth_headers)
    assert resp.status_code == 200
    assert [c["id"] for c in resp.json()] == [comment["id"]]

    resp = await client.patch(f"{base}/{comment['id']}",
                              json={"status": "approved"}, headers=auth_headers)
    assert resp.status_code == 200 and resp.json()["status"] == "approved"

    resp = await client.delete(f"{base}/{comment['id']}", headers=auth_headers)
    assert resp.status_code == 204
    resp = await client.get(base, headers=auth_headers)
    assert resp.json() == []

    # Blank/whitespace-only comment text is rejected; surrounding
    # whitespace is stripped from valid text.
    for blank in ("", "   ", "\t\n"):
        resp = await client.post(base, json={"text": blank}, headers=auth_headers)
        assert resp.status_code == 422, (blank, resp.text)
    resp = await client.post(base, json={"text": "  padded  "}, headers=auth_headers)
    assert resp.status_code == 201 and resp.json()["text"] == "padded"
    await client.delete(f"{base}/{resp.json()['id']}", headers=auth_headers)


async def test_comment_panel_api_cross_user_blocked(client, auth_headers, db_session, test_project):
    base = f"{API}/collaboration/projects/{test_project.id}/comments"
    resp = await client.post(base, json={"text": "private note", "timestamp_seconds": 1},
                             headers=auth_headers)
    comment_id = resp.json()["id"]
    _, other_headers = await _second_user(client, db_session)
    resp = await client.get(base, headers=other_headers)
    assert resp.status_code in (403, 404)
    resp = await client.post(base, json={"text": "intruder"}, headers=other_headers)
    assert resp.status_code in (403, 404)
    resp = await client.delete(f"{base}/{comment_id}", headers=other_headers)
    assert resp.status_code in (403, 404)
    await client.delete(f"{base}/{comment_id}", headers=auth_headers)


# ---------------------------------------------------------------- Gen CC

async def test_gen_cc_failure_is_explicit_error(client, auth_headers, db_session, test_project, tmp_path):
    """Transcription is opt-in and off in tests: Gen CC must return an
    explicit unavailable error (the UI surfaces it), never fake captions."""
    assert settings.TRANSCRIPTION_ENABLED is False
    asset = await _make_asset(db_session, test_project, tmp_path)
    resp = await client.post(f"{API}/analysis/generate-subtitles/{asset.id}",
                             headers=auth_headers)
    assert resp.status_code == 503, resp.text
    detail = resp.json()["detail"].lower()
    assert "transcription" in detail or "whisper" in detail or "speech" in detail

    resp = await client.get(f"{API}/analysis/subtitles/{asset.id}", headers=auth_headers)
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"].lower()

    _, other_headers = await _second_user(client, db_session)
    resp = await client.post(f"{API}/analysis/generate-subtitles/{asset.id}",
                             headers=other_headers)
    assert resp.status_code in (403, 404)


# ---------------------------------------------------------------- story <-> screenplay

async def _seed_timeline_with_transcript(db_session, project, asset):
    from app.models.analysis import TranscriptSegment
    from app.models.phase4 import Timeline, TimelineStatus

    tl = Timeline(
        id=uuid.uuid4(), project_id=project.id, version_number=1,
        timeline_json={
            "schema": "ai-video-director-timeline-v1", "fps": 30,
            "tracks": [{"id": "video-1", "type": "video", "track_index": 0, "clips": [
                {"id": "c1", "type": "video",
                 "source": {"media_asset_id": str(asset.id), "storage_key": asset.storage_key},
                 "source_start": 0.0, "source_end": 3.0,
                 "timeline_start": 0.0, "timeline_duration": 3.0},
                {"id": "c2", "type": "video",
                 "source": {"media_asset_id": str(asset.id), "storage_key": asset.storage_key},
                 "source_start": 3.0, "source_end": 6.0,
                 "timeline_start": 3.0, "timeline_duration": 3.0},
            ]}],
            "total_duration": 6.0,
        },
        total_duration=6.0, status=TimelineStatus.DRAFT,
    )
    db_session.add(tl)
    db_session.add_all([
        TranscriptSegment(media_asset_id=asset.id, start_time=0.5, end_time=2.0,
                          text="We begin at dawn.", speaker_id="SPEAKER_00"),
        TranscriptSegment(media_asset_id=asset.id, start_time=3.5, end_time=5.0,
                          text="Then everything changed.", speaker_id="SPEAKER_01"),
    ])
    await db_session.commit()
    return tl


async def test_to_screenplay_from_timeline_and_transcript(client, auth_headers, db_session, test_project, tmp_path):
    asset = await _make_asset(db_session, test_project, tmp_path)
    await _seed_timeline_with_transcript(db_session, test_project, asset)

    resp = await client.post(f"{API}/projects/{test_project.id}/ai-director/to-screenplay",
                             json={}, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source"] == "timeline"
    assert body["scenes_count"] == 2
    assert body["dialogue_count"] == 2
    assert body["characters_count"] == 2
    assert body["takes_count"] == 2

    resp = await client.get(f"{API}/screenplay/{body['screenplay_id']}", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    sp = resp.json()
    assert [s["scene_number"] for s in sp["scenes"]] == ["1", "2"]
    assert sp["scenes"][0]["dialogue"][0]["text"] == "We begin at dawn."
    assert sp["scenes"][0]["dialogue"][0]["character"] == "SPEAKER_00"
    assert sp["scenes"][1]["dialogue"][0]["text"] == "Then everything changed."
    assert sp["scenes"][0]["takes"][0]["media_asset_id"] == str(asset.id)


async def test_to_screenplay_from_story_candidate(client, auth_headers, db_session, test_project, tmp_path):
    from app.models.analysis import VideoShot
    from app.models.phase4 import StoryCandidate, StoryShot, StoryShotRole

    asset = await _make_asset(db_session, test_project, tmp_path)
    candidate = StoryCandidate(project_id=test_project.id, title="Dawn Story")
    db_session.add(candidate)
    await db_session.flush()
    for i, (start, end) in enumerate([(0.0, 3.0), (3.0, 6.0)]):
        shot = VideoShot(media_asset_id=asset.id, start_time=start, end_time=end,
                         duration=end - start, shot_index=i, detection_method="test")
        db_session.add(shot)
        await db_session.flush()
        db_session.add(StoryShot(story_candidate_id=candidate.id, video_shot_id=shot.id,
                                 sequence_order=i, start_time=start, end_time=end,
                                 role=StoryShotRole.HOOK if i == 0 else StoryShotRole.CLIMAX))
    await db_session.commit()

    resp = await client.post(f"{API}/projects/{test_project.id}/ai-director/to-screenplay",
                             json={"story_candidate_id": str(candidate.id)},
                             headers=auth_headers)
    assert resp.status_code == 201, resp.text
    assert resp.json()["source"] == "story_candidate"
    assert resp.json()["title"] == "Dawn Story"
    assert resp.json()["scenes_count"] == 2


async def test_to_screenplay_empty_project_and_ownership(client, auth_headers, db_session, test_project):
    resp = await client.post(f"{API}/projects/{test_project.id}/ai-director/to-screenplay",
                             json={}, headers=auth_headers)
    assert resp.status_code == 422
    assert "nothing to convert" in resp.json()["detail"].lower()

    _, other_headers = await _second_user(client, db_session)
    resp = await client.post(f"{API}/projects/{test_project.id}/ai-director/to-screenplay",
                             json={}, headers=other_headers)
    assert resp.status_code in (403, 404)

    resp = await client.post(f"{API}/projects/{test_project.id}/ai-director/to-screenplay",
                             json={"story_candidate_id": str(uuid.uuid4())},
                             headers=auth_headers)
    assert resp.status_code == 404


async def test_screenplay_to_timeline_roundtrip(client, auth_headers, db_session, test_project, tmp_path):
    asset = await _make_asset(db_session, test_project, tmp_path)
    await _seed_timeline_with_transcript(db_session, test_project, asset)
    resp = await client.post(f"{API}/projects/{test_project.id}/ai-director/to-screenplay",
                             json={}, headers=auth_headers)
    screenplay_id = resp.json()["screenplay_id"]

    resp = await client.post(
        f"{API}/projects/{test_project.id}/ai-director/screenplay-to-timeline",
        json={"screenplay_id": screenplay_id, "scene_duration": 4.0},
        headers=auth_headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["version_number"] == 2  # seeded timeline was v1
    assert body["scene_count"] == 2
    assert body["clips_with_media"] == 2 and body["clips_needing_media"] == 0
    assert body["total_duration"] == 8.0

    from sqlalchemy import select
    from app.models.phase4 import Timeline
    tl = (await db_session.execute(
        select(Timeline).where(Timeline.id == uuid.UUID(body["timeline_id"]))
    )).scalar_one()
    clips = tl.timeline_json["tracks"][0]["clips"]
    assert clips[0]["source"]["media_asset_id"] == str(asset.id)
    assert clips[0]["dialogue"] == ["We begin at dawn."]
    assert clips[1]["timeline_start"] == 4.0


async def test_screenplay_to_timeline_errors(client, auth_headers, db_session, test_project):
    resp = await client.post(
        f"{API}/projects/{test_project.id}/ai-director/screenplay-to-timeline",
        json={"screenplay_id": str(uuid.uuid4())}, headers=auth_headers)
    assert resp.status_code == 404

    resp = await client.post(f"{API}/screenplay/",
                             json={"project_id": str(test_project.id), "title": "Empty"},
                             headers=auth_headers)
    assert resp.status_code == 201, resp.text
    resp = await client.post(
        f"{API}/projects/{test_project.id}/ai-director/screenplay-to-timeline",
        json={"screenplay_id": resp.json()["id"]}, headers=auth_headers)
    assert resp.status_code == 422

    _, other_headers = await _second_user(client, db_session)
    resp = await client.post(
        f"{API}/projects/{test_project.id}/ai-director/screenplay-to-timeline",
        json={"screenplay_id": str(uuid.uuid4())}, headers=other_headers)
    assert resp.status_code in (403, 404)
