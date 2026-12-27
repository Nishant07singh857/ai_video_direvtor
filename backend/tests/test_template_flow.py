"""Template-upload flow tests: extract -> match -> generate (+render).

Seeded shots/perception rows stand in for a real analysis+perception run
(those pipelines have their own tests); the render test uses real ffmpeg
assets through the existing preview path.
"""

import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.timeline import validate_timeline
from app.models import MediaAsset, MediaStatus, MediaType, Timeline, User
from app.models.analysis import VideoShot
from app.models.perception import PerceptionEvent
from app.models.template import VideoTemplate

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
BASE = "/api/v1/templates"


async def make_asset(db, project, name, media_type=MediaType.VIDEO,
                     duration=10.0, width=720, height=1280):
    asset = MediaAsset(
        id=uuid.uuid4(), project_id=project.id, original_filename=name,
        storage_key=f"projects/{project.id}/{name}",
        mime_type="video/mp4" if media_type == MediaType.VIDEO else "image/png",
        checksum=f"chk-{name}", media_type=media_type, status=MediaStatus.READY,
        duration=duration, width=width, height=height, file_size=1024,
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


async def seed_reference(db, project, asset):
    """4 shots; perception makes slot 2 the salience climax, OCR on slot 0."""
    for i, (start, end) in enumerate([(0, 2), (2, 5), (5, 7), (7, 10)]):
        db.add(VideoShot(media_asset_id=asset.id, start_time=start, end_time=end,
                         duration=end - start, shot_index=i,
                         detection_method="test", confidence=0.9))
    events = [
        ("object_detection", "person", None, 0.9, 0.0, 2.0, "yolo"),
        ("ocr_text", "ocr_text", "WELCOME", 0.95, 0.0, 2.0, "ocr"),
        ("object_detection", "dog", None, 0.8, 2.0, 5.0, "yolo"),
        ("object_detection", "person", None, 0.95, 5.0, 7.0, "yolo"),
        ("object_detection", "dog", None, 0.9, 5.0, 7.0, "yolo"),
        ("object_detection", "cat", None, 0.7, 7.0, 10.0, "yolo"),
    ]
    for kind, label, text, conf, start, end, source in events:
        db.add(PerceptionEvent(
            project_id=project.id, media_asset_id=asset.id, kind=kind,
            label=label, text=text, confidence=conf, start_time=start,
            end_time=end, source=source, model_name="test",
        ))
    await db.commit()


async def extract(client, headers, project, asset, **extra):
    resp = await client.post(f"{BASE}/from-video", headers=headers, json={
        "project_id": str(project.id), "media_asset_id": str(asset.id),
        "name": "Ref Template", "run_analysis": False, **extra,
    })
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture
async def reference(db_session, test_project):
    asset = await make_asset(db_session, test_project, "ref.mp4")
    await seed_reference(db_session, test_project, asset)
    return asset


@pytest.fixture
async def template(client, auth_headers, test_project, reference):
    body = await extract(client, auth_headers, test_project, reference)
    return body["template"]


# ---------------------------------------------------------------- extraction

async def test_extract_slots_roles_themes_ocr_beatmap(
    client, auth_headers, test_project, test_user, reference
):
    body = await extract(client, auth_headers, test_project, reference)
    tpl = body["template"]
    assert tpl["created_by"] == str(test_user.id)
    assert tpl["project_id"] == str(test_project.id)
    assert tpl["is_public"] is False
    assert tpl["beatmap"] == [0.0, 2.0, 5.0, 7.0, 10.0]
    assert any("not music beats" in w for w in body["warnings"])
    assert body["analysis"]["ocr_text_slots"] == 1

    slots = tpl["media_slots"]
    assert [s["role"] for s in slots] == [
        "hook", "development", "climax", "resolution"]
    assert [s["duration"] for s in slots] == [2.0, 3.0, 2.0, 3.0]
    assert all(s["aspect_ratio"] == "9:16" for s in slots)
    assert slots[0]["target_theme"] == "person"
    assert slots[0]["text_placeholder"] == "WELCOME"
    assert slots[1]["target_theme"] == "dog"
    assert slots[1]["text_placeholder"] is None
    assert set(slots[2]["target_labels"]) == {"person", "dog"}
    assert slots[3]["target_theme"] == "cat"
    assert tpl["global_effects"]["source"]["beatmap_source"] == "shot_boundaries"

    got = await client.get(f"{BASE}/{tpl['id']}", headers=auth_headers)
    assert got.status_code == 200
    assert got.json()["template"]["id"] == tpl["id"]


async def test_extract_without_shots_single_slot_fallback(
    client, auth_headers, test_project, db_session
):
    asset = await make_asset(db_session, test_project, "plain.mp4", duration=6.0)
    body = await extract(client, auth_headers, test_project, asset)
    slots = body["template"]["media_slots"]
    assert len(slots) == 1 and slots[0]["duration"] == 6.0
    assert slots[0]["target_theme"] is None
    assert any("single slot" in w for w in body["warnings"])
    assert any("no perception events" in w for w in body["warnings"])


async def test_extract_no_shots_no_duration_is_honest_422(
    client, auth_headers, test_project, db_session
):
    asset = await make_asset(db_session, test_project, "nodur.mp4", duration=None)
    resp = await client.post(f"{BASE}/from-video", headers=auth_headers, json={
        "project_id": str(test_project.id), "media_asset_id": str(asset.id),
        "name": "X", "run_analysis": False,
    })
    assert resp.status_code == 422
    assert "run analysis" in resp.json()["detail"]


async def test_extract_rejects_photo_source(
    client, auth_headers, test_project, db_session
):
    photo = await make_asset(db_session, test_project, "p.png",
                             media_type=MediaType.IMAGE, duration=None)
    resp = await client.post(f"{BASE}/from-video", headers=auth_headers, json={
        "project_id": str(test_project.id), "media_asset_id": str(photo.id),
        "name": "X", "run_analysis": False,
    })
    assert resp.status_code == 422


async def test_extract_triggers_shot_analysis_when_missing(
    client, auth_headers, test_project, db_session, monkeypatch
):
    asset = await make_asset(db_session, test_project, "needs.mp4", duration=4.0)
    from app.core import database
    from app.services import media_analysis

    class FakeAnalysis:
        async def analyze_media(self, media_asset_id, analysis_types=None):
            assert analysis_types == ["shot_detection"]
            async with database.async_session_maker() as db:
                for i, (s, e) in enumerate([(0, 1.5), (1.5, 4.0)]):
                    db.add(VideoShot(media_asset_id=media_asset_id, start_time=s,
                                     end_time=e, duration=e - s, shot_index=i,
                                     detection_method="fake"))
                await db.commit()
            return {"jobs": {}}

    monkeypatch.setattr(media_analysis, "get_media_analysis_service",
                        lambda: FakeAnalysis())
    resp = await client.post(f"{BASE}/from-video", headers=auth_headers, json={
        "project_id": str(test_project.id), "media_asset_id": str(asset.id),
        "name": "Triggered",
    })
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["analysis"]["triggered_analysis"] is True
    assert [s["duration"] for s in body["template"]["media_slots"]] == [1.5, 2.5]


# ------------------------------------------------------------------- matching

async def _candidate_with_label(db, project, name, label, **kw):
    asset = await make_asset(db, project, name, **kw)
    if label:
        db.add(PerceptionEvent(
            project_id=project.id, media_asset_id=asset.id,
            kind="object_detection", label=label, confidence=0.9,
            start_time=0.0, end_time=1.0, source="yolo", model_name="test",
        ))
        await db.commit()
    return asset


async def test_match_scores_labels_and_allows_photos(
    client, auth_headers, test_project, db_session, template
):
    person_vid = await _candidate_with_label(
        db_session, test_project, "person.mp4", "person", duration=3.0)
    dog_photo = await _candidate_with_label(
        db_session, test_project, "dog.png", "dog",
        media_type=MediaType.IMAGE, duration=None)
    cat_vid = await _candidate_with_label(
        db_session, test_project, "cat.mp4", "cat", duration=4.0)
    plain_vid = await _candidate_with_label(
        db_session, test_project, "plain.mp4", None, duration=2.5)
    audio = await make_asset(db_session, test_project, "song.mp3",
                             media_type=MediaType.AUDIO, duration=30.0,
                             width=None, height=None)

    resp = await client.post(
        f"{BASE}/{template['id']}/match", headers=auth_headers, json={
            "project_id": str(test_project.id),
            "media_asset_ids": [str(a.id) for a in
                                (person_vid, dog_photo, cat_vid, plain_vid, audio)],
            "texts": {"0": "Hello"},
        })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["unfilled_slots"] == []
    assert any("audio" in w for w in body["warnings"])
    by_slot = {a["slot_index"]: a for a in body["assignments"]}
    assert by_slot[0]["media_asset_id"] == str(person_vid.id)
    assert by_slot[0]["matched_labels"] == ["person"]
    assert by_slot[1]["media_asset_id"] == str(dog_photo.id)
    assert by_slot[1]["media_type"] == "image"
    assert by_slot[3]["media_asset_id"] == str(cat_vid.id)
    # No reuse, breakdown present, scores in range.
    assert len({a["media_asset_id"] for a in body["assignments"]}) == 4
    for a in body["assignments"]:
        assert 0 <= a["score"] <= 1
        assert set(a["score_breakdown"]) == {
            "label_overlap", "aspect", "duration", "media_type"}


async def test_match_insufficient_media_lists_unfilled(
    client, auth_headers, test_project, db_session, template
):
    a = await make_asset(db_session, test_project, "a.mp4")
    b = await make_asset(db_session, test_project, "b.png",
                         media_type=MediaType.IMAGE, duration=None)
    resp = await client.post(
        f"{BASE}/{template['id']}/match", headers=auth_headers, json={
            "project_id": str(test_project.id),
            "media_asset_ids": [str(a.id), str(b.id)],
        })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["assignments"]) == 2
    assert len(body["unfilled_slots"]) == 2
    assert any("unfilled slots" in w for w in body["warnings"])

    # Generate from the same insufficient set is an honest 422, no reuse.
    gen = await client.post(
        f"{BASE}/{template['id']}/generate", headers=auth_headers, json={
            "project_id": str(test_project.id),
            "media_asset_ids": [str(a.id), str(b.id)],
        })
    assert gen.status_code == 422
    assert gen.json()["detail"]["unfilled_slots"] == body["unfilled_slots"]


# ------------------------------------------------------------------ generate

async def test_generate_mixed_photo_video_timeline(
    client, auth_headers, test_project, db_session, template
):
    v1 = await make_asset(db_session, test_project, "v1.mp4", duration=5.0)
    photo = await make_asset(db_session, test_project, "p.png",
                             media_type=MediaType.IMAGE, duration=None)
    short = await make_asset(db_session, test_project, "short.mp4", duration=1.0)
    v4 = await make_asset(db_session, test_project, "v4.mp4", duration=5.0)

    resp = await client.post(
        f"{BASE}/{template['id']}/generate", headers=auth_headers, json={
            "project_id": str(test_project.id),
            "assignments": [
                {"slot_index": 0, "media_asset_id": str(v1.id)},
                {"slot_index": 1, "media_asset_id": str(photo.id)},
                {"slot_index": 2, "media_asset_id": str(short.id)},
                {"slot_index": 3, "media_asset_id": str(v4.id)},
            ],
            "texts": {"0": "Hello World"},
        })
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["timeline_id"]
    assert any("shortened" in w for w in body["warnings"])
    tl = body["timeline"]
    assert validate_timeline(tl) == []
    assert (tl["resolution_width"], tl["resolution_height"]) == (720, 1280)

    clips = tl["tracks"][0]["clips"]
    assert [c["timeline_duration"] for c in clips] == [2.0, 3.0, 1.0, 3.0]
    # Photo clip carries Ken Burns props the compiler zoompans.
    assert clips[1]["properties"]["ken_burns"]["zoom_end"] > 1.0
    assert clips[1]["properties"]["media_type"] == "image"
    # xfade transition on every clip except the last; starts overlap by it.
    for clip in clips[:-1]:
        assert clip["properties"]["transition"]["type"] == "fade"
    assert "transition" not in clips[-1]["properties"]
    assert clips[1]["timeline_start"] == pytest.approx(2.0 - 0.5)
    assert tl["total_duration"] == pytest.approx(clips[-1]["timeline_end"])
    # Text slot rendered as a graphics layer over slot 0.
    layers = tl["graphics_layers"]
    assert len(layers) == 1 and layers[0]["content"] == "Hello World"
    # Exact segment boundary: slot 0 text ends where clip 1 starts
    # (2.0 - 0.5 xfade overlap), not after the transition.
    assert layers[0]["start_time"] == 0.0
    assert layers[0]["end_time"] == clips[1]["timeline_start"] == 1.5
    assert layers[0]["duration"] == 1.5
    assert clips[0]["properties"]["text_overlay"]["text"] == "Hello World"

    row = (await db_session.execute(
        select(Timeline).where(Timeline.id == uuid.UUID(body["timeline_id"]))
    )).scalar_one()
    assert row.project_id == test_project.id
    assert row.timeline_json["template_id"] == template["id"]


async def test_generate_auto_match_and_placeholder_text_opt_in(
    client, auth_headers, test_project, db_session, template
):
    assets = [await make_asset(db_session, test_project, f"m{i}.mp4", duration=5.0)
              for i in range(4)]
    resp = await client.post(
        f"{BASE}/{template['id']}/generate", headers=auth_headers, json={
            "project_id": str(test_project.id),
            "media_asset_ids": [str(a.id) for a in assets],
            "use_placeholder_text": True,
        })
    assert resp.status_code == 201, resp.text
    layers = resp.json()["timeline"]["graphics_layers"]
    assert [layer["content"] for layer in layers] == ["WELCOME"]


# ------------------------------------------------------------------ ownership

async def _other_user_headers(client, db):
    from app.core.security import get_password_hash
    user = User(email="other@example.com",
                hashed_password=get_password_hash("otherpassword"),
                full_name="Other")
    db.add(user)
    await db.commit()
    await db.refresh(user)
    resp = await client.post("/api/v1/auth/login", data={
        "username": user.email, "password": "otherpassword"})
    client.cookies.clear()
    return user, {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def test_ownership_private_template_hidden_from_others(
    client, auth_headers, test_project, db_session, template, reference
):
    _user, other = await _other_user_headers(client, db_session)
    assert (await client.get(f"{BASE}/{template['id']}",
                             headers=other)).status_code == 404
    assert (await client.post(
        f"{BASE}/{template['id']}/match", headers=other, json={
            "project_id": str(test_project.id),
            "media_asset_ids": [str(reference.id)],
        })).status_code == 404
    assert (await client.post(
        f"{BASE}/{template['id']}/generate", headers=other, json={
            "project_id": str(test_project.id),
            "media_asset_ids": [str(reference.id)],
        })).status_code == 404
    # Extracting from someone else's project is a 404 too.
    assert (await client.post(f"{BASE}/from-video", headers=other, json={
        "project_id": str(test_project.id),
        "media_asset_id": str(reference.id), "name": "Steal",
        "run_analysis": False,
    })).status_code == 404
    # Unauthenticated is 401.
    assert (await client.get(f"{BASE}/{template['id']}")).status_code == 401


async def test_public_template_visible_and_list_includes_own(
    client, auth_headers, test_project, db_session, reference, template
):
    _user, other = await _other_user_headers(client, db_session)
    public = await extract(client, auth_headers, test_project, reference,
                           is_public=True, name="Public One")
    got = await client.get(f"{BASE}/{public['template']['id']}", headers=other)
    assert got.status_code == 200

    listed = await client.get(BASE, headers=auth_headers)
    ids = {t["id"] for t in listed.json()["templates"]}
    assert template["id"] in ids and public["template"]["id"] in ids
    listed_other = await client.get(BASE, headers=other)
    other_ids = {t["id"] for t in listed_other.json()["templates"]}
    assert public["template"]["id"] in other_ids
    assert template["id"] not in other_ids


def test_migration_chain_and_model_columns():
    versions = Path(__file__).resolve().parents[1] / "alembic/versions"
    text = (versions / "b3d5f7a91c2e_add_template_ownership.py").read_text()
    assert 'down_revision: Union[str, None] = "a7c9e1f04b2d"' in text
    assert "created_by" in VideoTemplate.__table__.columns
    assert "project_id" in VideoTemplate.__table__.columns


# --------------------------------------------------------------------- render

@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="ffmpeg/ffprobe required")
async def test_generated_timeline_renders_preview(
    client, auth_headers, test_project, db_session, tmp_path, monkeypatch
):
    """Real assets: video + photo + text + xfade through preview render."""
    from app.models.rendering import RenderPreset, RenderPresetPlatform
    from app.services.preview_service import PreviewService
    from app.services.storage import LocalStorageService

    storage_mod = __import__("app.services.storage", fromlist=["_local_storage"])
    isolated = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(storage_mod, "_local_storage", isolated)

    def write_asset_file(key, args):
        path = Path(isolated.get_path(key))
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([FFMPEG, "-y", *args, str(path)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return path

    # Reference template: 2 slots x 1.2s, vertical.
    ref = await make_asset(db_session, test_project, "ref.mp4",
                           duration=2.4, width=180, height=320)
    for i, (s, e) in enumerate([(0, 1.2), (1.2, 2.4)]):
        db_session.add(VideoShot(media_asset_id=ref.id, start_time=s, end_time=e,
                                 duration=e - s, shot_index=i,
                                 detection_method="test"))
    await db_session.commit()
    tpl = (await extract(client, auth_headers, test_project, ref))["template"]

    vid = await make_asset(db_session, test_project, "clip.mp4",
                           duration=1.5, width=180, height=320)
    write_asset_file(vid.storage_key, [
        "-f", "lavfi", "-i", "testsrc2=size=180x320:rate=24", "-t", "1.5",
        "-c:v", "libx264", "-pix_fmt", "yuv420p"])
    photo = await make_asset(db_session, test_project, "still.png",
                             media_type=MediaType.IMAGE, duration=None,
                             width=180, height=320)
    write_asset_file(photo.storage_key, [
        "-f", "lavfi", "-i", "color=c=teal:size=180x320", "-frames:v", "1"])

    gen = await client.post(
        f"{BASE}/{tpl['id']}/generate", headers=auth_headers, json={
            "project_id": str(test_project.id),
            "assignments": [
                {"slot_index": 0, "media_asset_id": str(vid.id)},
                {"slot_index": 1, "media_asset_id": str(photo.id)},
            ],
            "texts": {"0": "HELLO"},
        })
    assert gen.status_code == 201, gen.text
    timeline_id = uuid.UUID(gen.json()["timeline_id"])

    db_session.add(RenderPreset(
        name="Preview (Fast)", platform=RenderPresetPlatform.CUSTOM,
        width=640, height=360, fps=24, video_codec="libx264", crf=35,
        preset="ultrafast", audio_codec="aac", audio_bitrate="64k",
        pixel_format="yuv420p", container="mp4", is_default=True))
    await db_session.commit()

    svc = PreviewService()
    job = await svc.create_preview_job(test_project.id, timeline_id,
                                       test_project.user_id)
    assert job.success and job.render_job
    result = await svc.execute_preview_render(job.render_job.id)
    assert result.success, result.error
    assert Path(result.output_path).stat().st_size > 0

    probe = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-show_entries",
         "format=duration", "-of", "json", result.output_path],
        check=True, capture_output=True, text=True)
    data = json.loads(probe.stdout)
    stream = data["streams"][0]
    assert stream["height"] > stream["width"]  # vertical preserved
    # 1.2 + 1.2 - 0.5 xfade overlap = 1.9s (allow encoder slack).
    assert 1.4 < float(data["format"]["duration"]) < 2.4
