"""Auto pro-editor + template catalog + 3D effects tests."""
import uuid

import pytest

from app.models.media import MediaAsset, MediaStatus, MediaType
from app.services.auto_editor_service import parse_instruction, validate_llm_plan
from app.services.template_catalog_service import (
    build_catalog, catalog_count, get_catalog_template, search_catalog,
)


def test_parse_hinglish_instruction():
    intent = parse_instruction(
        'Monto jungle me jaye, phir hiran se mile, aakhir me dosti ho jaye, '
        '30 second vertical reel, 3d animation, title "Monto Aur Hiran", '
        'music lagao, captions bhi')
    assert intent["duration_seconds"] == 30
    assert intent["aspect_ratio"] == "9:16"
    assert intent["three_d"] is True
    assert intent["transition_style"] == "cube_flip"
    assert intent["title"] == "Monto Aur Hiran"
    assert intent["music_requested"] is True
    assert intent["captions"] is True
    assert {"monto", "hiran", "jungle", "dost"} <= set(intent["requested_entities"])
    assert len(intent["beats"]) >= 3


def test_parse_english_and_hindi_numbers():
    intent = parse_instruction("tees second ki khush wali video, tez cuts, vibrant rang")
    assert intent["duration_seconds"] == 30
    assert intent["mood"] == "happy"
    assert intent["pace"] == "fast"
    assert intent["color_style"] == "vibrant"
    intent2 = parse_instruction("1 minute horizontal youtube video, slow, cinematic")
    assert intent2["duration_seconds"] == 60
    assert intent2["aspect_ratio"] == "16:9"
    assert intent2["pace"] == "slow"


def test_llm_plan_validation_rejects_hallucinated_asset():
    good = {"clips": [{"media_asset_id": "a1", "duration_seconds": 3}],
            "aspect_ratio": "9:16"}
    assert validate_llm_plan(good, {"a1"}) is not None
    bad = {"clips": [{"media_asset_id": "invented", "duration_seconds": 3}]}
    assert validate_llm_plan(bad, {"a1"}) is None
    assert validate_llm_plan({"clips": []}, {"a1"}) is None
    assert validate_llm_plan("nope", {"a1"}) is None


def test_catalog_count_and_coverage():
    assert 100 <= catalog_count() <= 200
    catalog = build_catalog()
    groups = {t["group"] for t in catalog}
    assert {"business", "marketing", "travel", "personal",
            "3d_animation"} <= groups
    categories = {t["category"] for t in catalog}
    for needed in ("sale-offer", "restaurant-menu", "real-estate",
                   "festival-offer", "instagram-reel-ad", "whatsapp-promo",
                   "tour-package", "honeymoon", "birthday", "wedding",
                   "kids-kahani", "kids-3d-kahani", "job-hiring",
                   "price-list", "flash-sale", "flight-offer"):
        assert needed in categories, needed
    aspects = {t["aspect_ratio"] for t in catalog}
    assert {"9:16", "16:9", "1:1"} <= aspects
    for tpl in catalog:
        assert tpl["slot_count"] == len(tpl["slots"]) >= 3
        assert tpl["slots"][0]["role"] == "hook"
        assert tpl["preview_kind"] == "style_card"
        if tpl["group"] in ("business", "marketing"):
            kinds = [s["slot_kind"] for s in tpl["slots"]]
            assert "cta" in kinds and "offer_price" in kinds, tpl["slug"]
        if tpl["group"] == "3d_animation":
            assert tpl["three_d"] is True


def test_catalog_search():
    assert search_catalog(q="sale")["total"] >= 4
    assert search_catalog(group="travel")["total"] >= 20
    assert search_catalog(aspect_ratio="9:16")["total"] >= 50
    assert get_catalog_template("kids-3d-kahani-reel-3d") is not None


async def _asset(db, project, name, media_type=MediaType.VIDEO, duration=12.0):
    asset = MediaAsset(
        id=uuid.uuid4(), project_id=project.id, original_filename=name,
        storage_key=f"media/{uuid.uuid4()}-{name}",
        media_type=media_type,
        mime_type="video/mp4" if media_type == MediaType.VIDEO else "image/jpeg",
        file_size=1000, checksum="x" * 64, duration=duration,
        width=1080, height=1920, fps=30,
        audio_codec="aac" if media_type == MediaType.VIDEO else None,
        status=MediaStatus.READY)
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


@pytest.mark.asyncio
async def test_auto_editor_api_hinglish_3d(client, auth_headers, db_session,
                                           test_project):
    clip = await _asset(db_session, test_project, "monto-jungle.mp4")
    photo = await _asset(db_session, test_project, "hiran-photo.jpg",
                         MediaType.IMAGE, duration=None)
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "Monto jungle me jaye, phir hiran se mile, "
                             "aakhir me dosti, 15 second vertical, 3d animation",
              "media_asset_ids": [str(clip.id), str(photo.id)],
              "render": "none"})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["mode"] == "deterministic_parser"
    assert data["aspect_ratio"] == "9:16"
    assert data["decisions"] and data["explanations"]
    clips = data["timeline"]["tracks"][0]["clips"]
    assert clips[0]["properties"]["role"] == "hook"
    assert any(c["properties"].get("effects") for c in clips)
    # hiran is in a filename -> verified; dosti/dost is not in evidence.
    missing = {m["requested"] for m in data["missing_requests"]}
    assert "hiran" not in missing and "dost" in missing
    # Re-run with changed instruction -> new version (idempotent-ish).
    resp2 = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "10 second square, khush wala",
              "media_asset_ids": [str(clip.id)], "render": "none"})
    assert resp2.status_code == 201
    assert resp2.json()["version_number"] == data["version_number"] + 1
    assert resp2.json()["aspect_ratio"] == "1:1"


@pytest.mark.asyncio
async def test_auto_editor_no_media_honest_422(client, auth_headers, test_project):
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "video banao", "render": "none"})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_catalog_api_and_apply(client, auth_headers, db_session, test_project):
    resp = await client.get("/api/v1/templates/catalog?group=business&limit=5",
                            headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["catalog_total"] >= 100
    assert len(resp.json()["templates"]) == 5
    asset = await _asset(db_session, test_project, "shop.mp4")
    resp = await client.post(
        "/api/v1/templates/catalog/sale-offer-reel-fast/apply",
        headers=auth_headers,
        json={"project_id": str(test_project.id),
              "media_asset_ids": [str(asset.id)]})
    assert resp.status_code == 201, resp.text
    assert resp.json()["timeline_id"]
    # Apply with instruction goes through auto-editor.
    resp = await client.post(
        "/api/v1/templates/catalog/kids-3d-kahani-reel-3d/apply",
        headers=auth_headers,
        json={"project_id": str(test_project.id),
              "media_asset_ids": [str(asset.id)],
              "instruction": "Monto ki 3d kahani, 15 second"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["template_slug"] == "kids-3d-kahani-reel-3d"


@pytest.mark.asyncio
async def test_every_catalog_template_structure_valid():
    for tpl in build_catalog():
        assert tpl["duration_seconds"] > 0
        total = sum(s["duration"] for s in tpl["slots"])
        assert abs(total - tpl["duration_seconds"]) < 0.01, tpl["slug"]
        for slot in tpl["slots"]:
            assert slot["duration"] > 0
            assert slot["text_placeholder"]


@pytest.mark.asyncio
async def test_blender_honest_501_when_absent(client, auth_headers, test_project,
                                              monkeypatch):
    monkeypatch.setattr("app.api.auto_editor.shutil.which", lambda _: None)
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor/blender",
        headers=auth_headers, json={"title": "Monto 3D"})
    assert resp.status_code == 501
    assert "Blender" in resp.text


@pytest.mark.asyncio
async def test_capabilities_honest_labels(client, auth_headers):
    resp = await client.get("/api/v1/auto-editor/capabilities",
                            headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["template_catalog_count"] >= 100
    assert "3D character" in data["three_d_note"]


def test_compiler_3d_effects_and_transitions():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from video_engine.rendering.timeline_to_ffmpeg import (
        TRANSITION_MAP, TimelineCompiler, apply_xfade_transitions,
    )
    assert TRANSITION_MAP["cube_flip"] == "squeezeh"
    assert TRANSITION_MAP["page_turn"] == "hlwind"
    seg = apply_xfade_transitions(
        ["[0:v]", "[1:v]"],
        [{"type": "cube_flip", "duration": 0.4}])
    assert "xfade=transition=squeezeh" in seg
    # Regression: offsets must use real clip durations, not the 5s default
    # (wrong offsets rendered black after the first clip).
    seg2 = apply_xfade_transitions(
        ["[0:v]", "[1:v]", "[2:v]"],
        [{"type": "cube_flip", "duration": 0.5}] * 2,
        durations=[3.75, 3.75, 3.75])
    assert "offset=3.25" in seg2 and "offset=6.5" in seg2
    compiler = TimelineCompiler.__new__(TimelineCompiler)
    filters = compiler._build_clip_effects(
        {"effects": [{"type": "PARALLAX_3D"}, {"type": "PERSPECTIVE_TILT"}]})
    assert any("perspective" in f and "crop" in f for f in filters)
    assert any(f.startswith("perspective") for f in filters)
