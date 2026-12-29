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
        # Advertised = final: slot sum minus transition overlap.
        total = sum(s["duration"] for s in tpl["slots"]) - sum(
            s["transition"]["duration"] for s in tpl["slots"])
        assert abs(total - tpl["duration_seconds"]) < 0.01, tpl["slug"]
        assert abs(tpl["final_duration_seconds"]
                   - tpl["duration_seconds"]) < 0.01, tpl["slug"]
        for slot in tpl["slots"]:
            assert slot["duration"] > 0
            assert slot["text_placeholder"]


@pytest.mark.asyncio
async def test_blender_honest_501_when_absent(client, auth_headers, test_project,
                                              monkeypatch):
    # Boundary mock: Blender binary resolution (BLENDER_PATH/PATH).
    monkeypatch.setattr("app.api.auto_editor.resolve_blender", lambda: None)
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
    # Regression (2026-12-28 kids kahani 16:9 export fail): parallax
    # crop iw/1.24 at 1920x1080 = 1919x1079 odd size, xfade ne reject
    # kiya.  Crop even hona chahiye aur effects ke baad clip wapas
    # output size par scale hona chahiye.
    assert any("trunc(iw/1.24/2)*2" in f for f in filters)
    from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip
    clips = [
        ResolvedClip(
            clip_id=f"v{i}", track_type="video", source_path="in.mp4",
            source_start=0, source_end=4, source_duration=4,
            timeline_start=i * 3.5, timeline_end=i * 3.5 + 4,
            timeline_duration=4, sequence_order=i,
            properties={"effects": [{"type": "PARALLAX_3D"}],
                        "transition": {"type": "fade", "duration": 0.5}})
        for i in range(2)]
    graph = TimelineCompiler().compile(
        {"total_duration": 7.5}, clips,
        {"width": 1920, "height": 1080, "fps": 30}
    ).ffmpeg_inputs.filter_complex
    assert "xfade" in graph
    # Har parallax clip ke baad scale-back output size par.
    assert graph.count("scale=1920:1080") >= 2


@pytest.mark.asyncio
async def test_long_form_uses_all_footage_chronological_with_warning(
        client, auth_headers, db_session, test_project):
    # 10 assets x 20s = 200s footage, 600s (10 minute) target: every
    # segment once, chronological, full length, honest shortfall warning.
    assets = [await _asset(db_session, test_project, f"clip-{i:02d}.mp4",
                           duration=20.0) for i in range(10)]
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "10 minute ki proper kahani wali video banao",
              "media_asset_ids": [str(a.id) for a in assets],
              "render": "none"})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    clips = data["timeline"]["tracks"][0]["clips"]
    assert len(clips) == 10
    assert [c["source"]["media_asset_id"] for c in clips] == \
        [str(a.id) for a in assets]  # chronological, no repeats
    assert all(abs(c["timeline_duration"] - 20.0) < 0.01 for c in clips)
    # 200s minus rulebook transition overlaps (hook hard cuts, climax
    # zoom, end fade) — pehle flat 9 x 0.5s tha.
    overlap = sum(c["properties"]["transition"]["duration"]
                  for c in clips[:-1])
    assert abs(data["duration_seconds"] - (200.0 - overlap)) < 0.6
    assert clips[0]["properties"]["transition"]["type"] == "hard_cut"
    assert clips[0]["properties"]["role"] == "hook"
    assert clips[-1]["properties"]["role"] == "resolution"
    assert any(c["properties"]["role"] == "climax" for c in clips)
    assert any("Footage kam hai" in w and "400s kam" in w
               for w in data["warnings"]), data["warnings"]
    assert any("Footage kam hai" in e for e in data["explanations"])
    assert any("Long-form" in e and "chronological" in e
               for e in data["explanations"])


@pytest.mark.asyncio
async def test_long_form_proportional_scale_hits_target(
        client, auth_headers, db_session, test_project):
    assets = [await _asset(db_session, test_project, f"scene-{i:02d}.mp4",
                           duration=20.0) for i in range(10)]
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "150 second ki video, saari footage kram se",
              "media_asset_ids": [str(a.id) for a in assets],
              "render": "none"})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    clips = data["timeline"]["tracks"][0]["clips"]
    assert len(clips) == 10
    assert abs(data["duration_seconds"] - 150.0) < 1.0
    assert not any("Footage kam hai" in w for w in data["warnings"])


@pytest.mark.asyncio
async def test_slow_motion_speed_written_to_clip_properties(
        client, auth_headers, db_session, test_project):
    asset = await _asset(db_session, test_project, "slow.mp4", duration=20.0)
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "slow motion me 10 second ki video",
              "media_asset_ids": [str(asset.id)], "render": "none"})
    assert resp.status_code == 201, resp.text
    clips = resp.json()["timeline"]["tracks"][0]["clips"]
    assert clips and all(c["properties"].get("speed") == 0.5 for c in clips)
    # Source span stays the real footage span (not inflated to timeline).
    for c in clips:
        assert abs(c["source_duration"]
                   - (c["source_end"] - c["source_start"])) < 0.01
        assert c["timeline_duration"] > c["source_duration"]


def test_compiler_honours_speed_property_setpts_and_atempo():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from video_engine.rendering.timeline_to_ffmpeg import (
        ResolvedClip, TimelineCompiler,
    )
    # Speed only in properties, durations equal: compiler must still
    # slow video (setpts=2*PTS) and audio (atempo=0.5).
    video = ResolvedClip(
        clip_id="v1", track_type="video", source_path="in.mp4",
        source_start=0, source_end=10, source_duration=10,
        timeline_start=0, timeline_end=10, timeline_duration=10,
        sequence_order=0, properties={"speed": 0.5})
    audio = ResolvedClip(
        clip_id="a1", track_type="audio", source_path="in.mp4",
        source_start=0, source_end=10, source_duration=10,
        timeline_start=0, timeline_end=10, timeline_duration=10,
        sequence_order=0, properties={"speed": 0.5, "role": "primary"},
        track_index=1)
    result = TimelineCompiler().compile(
        {"total_duration": 10}, [video, audio],
        {"width": 160, "height": 90, "fps": 24})
    graph = result.ffmpeg_inputs.filter_complex
    assert "setpts=2*PTS" in graph
    assert "atempo=0.5" in graph
    # Auto-editor shape (speed + matching durations) must not double-apply.
    video2 = ResolvedClip(
        clip_id="v2", track_type="video", source_path="in.mp4",
        source_start=0, source_end=5, source_duration=5,
        timeline_start=0, timeline_end=10, timeline_duration=10,
        sequence_order=0, properties={"speed": 0.5})
    result2 = TimelineCompiler().compile(
        {"total_duration": 10}, [video2],
        {"width": 160, "height": 90, "fps": 24})
    graph2 = result2.ffmpeg_inputs.filter_complex
    assert "setpts=2*PTS" in graph2 and "setpts=4*PTS" not in graph2


def test_parse_offer_price_cta_business_ad():
    intent = parse_instruction(
        "business sale ad banao, 25 second vertical reel, "
        "offer 50% off sirf is hafte, price Rs 499, "
        "aakhir me WhatsApp par order karo")
    assert intent["offer_text"] and "50%" in intent["offer_text"]
    assert intent["price_text"] == "Rs 499"
    assert intent["cta_text"] == "WhatsApp Par Order Karo"


def test_instagram_trending_templates():
    """Research 2026-12-26 formats: vertical reel, hook-first, searchable."""
    ig = [t for t in build_catalog() if t["group"] == "instagram_trending"]
    assert len(ig) >= 40
    assert all(t["aspect_ratio"] == "9:16" for t in ig)
    cats = {t["category"] for t in ig}
    for needed in ("ig-grwm", "ig-pov-walk", "ig-day-in-life",
                   "ig-before-after-rewind", "ig-beat-sync", "ig-photo-dump",
                   "ig-myth-vs-fact", "ig-silent-text-story",
                   "ig-delayed-payoff", "ig-comedy-skit", "ig-carousel-reel",
                   "ig-year-recap", "ig-photo-inside-photo"):
        assert needed in cats, needed
    assert search_catalog(group="instagram_trending")["total"] == len(ig)
    assert search_catalog(q="instagram")["total"] >= len(ig)
    assert search_catalog(q="grwm")["total"] >= 2
    for tpl in ig:
        assert tpl["slots"][0]["role"] == "hook"
        assert tpl["slots"][-1]["role"] == "resolution"


def test_instagram_is_separate_section():
    ig = search_catalog(section="instagram", limit=200)
    lib = search_catalog(section="library", limit=200)
    assert ig["total"] >= 40
    assert all(t["group"] == "instagram_trending" for t in ig["templates"])
    assert all(t["group"] != "instagram_trending" for t in lib["templates"])
    assert ig["total"] + lib["total"] == ig["catalog_total"]
