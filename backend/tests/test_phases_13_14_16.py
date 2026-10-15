import uuid
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models import Timeline, Project
from app.models.compositing import ClipCompositing, BlendMode
from app.models.graphics import GraphicsLayer, GraphicsLayerType
from app.models.effects import Effect, EffectType
from app.services.compositing_service import (
    apply_blend_mode,
    set_clip_opacity,
    apply_picture_in_picture,
    get_clip_compositing,
)
from video_engine.rendering.timeline_to_ffmpeg import TimelineCompiler


@pytest.fixture
async def sample_project_and_timeline(db_session: AsyncSession, test_user):
    project = Project(
        name="Test Project Phases 13 14 16",
        user_id=test_user.id,
    )
    db_session.add(project)
    await db_session.commit()
    await db_session.refresh(project)

    timeline = Timeline(
        project_id=project.id,
        version_number=1,
        total_duration=10.0,
        timeline_json={
            "tracks": [
                {
                    "id": "track-video-1",
                    "type": "video",
                    "clips": [
                        {
                            "id": "clip-alpha",
                            "start": 0.0,
                            "duration": 5.0,
                            "properties": {},
                        },
                        {
                            "id": "clip-beta",
                            "start": 5.0,
                            "duration": 5.0,
                            "properties": {},
                        },
                    ],
                }
            ],
            "graphics_layers": [],
        },
    )
    db_session.add(timeline)
    await db_session.commit()
    await db_session.refresh(timeline)
    return project, timeline


# ===========================================================================
# Phase 13 Compositing Tests
# ===========================================================================

@pytest.mark.asyncio
async def test_compositing_service_blend_modes(db_session: AsyncSession, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline
    modes = ["normal", "multiply", "screen", "overlay", "darken", "lighten", "soft_light", "hard_light"]

    for mode in modes:
        comp = await apply_blend_mode(
            clip_id="clip-alpha",
            blend_mode=mode,
            opacity=0.85,
            db=db_session,
        )
        assert comp.blend_mode.value == mode
        assert comp.opacity == 0.85

    # Check set_clip_opacity
    comp = await set_clip_opacity("clip-alpha", 0.5, db=db_session)
    assert comp.opacity == 0.5


@pytest.mark.asyncio
async def test_compositing_service_picture_in_picture(db_session: AsyncSession, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline
    pip_res = await apply_picture_in_picture(
        timeline_id=timeline.id,
        main_clip_id="clip-alpha",
        overlay_clip_id="clip-beta",
        position="top-right",
        size=0.25,
        db=db_session,
    )
    assert pip_res["status"] == "success"
    assert pip_res["position_x"] == 0.35
    assert pip_res["position_y"] == -0.35
    assert pip_res["scale_x"] == 0.25
    assert pip_res["scale_y"] == 0.25

    # Verify query
    comp_data = await get_clip_compositing("clip-beta", db=db_session)
    assert comp_data["position_x"] == 0.35
    assert comp_data["scale_x"] == 0.25


@pytest.mark.asyncio
async def test_compositing_api_endpoints(client: AsyncClient, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline

    # 1. POST /api/v1/compositing/blend-mode
    resp = await client.post(
        "/api/v1/compositing/blend-mode",
        json={"clip_id": "clip-alpha", "blend_mode": "overlay", "opacity": 0.75},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["blend_mode"] == "overlay"
    assert data["opacity"] == 0.75

    # 2. POST /api/v1/compositing/picture-in-picture
    resp = await client.post(
        "/api/v1/compositing/picture-in-picture",
        json={
            "timeline_id": str(timeline.id),
            "main_clip_id": "clip-alpha",
            "overlay_clip_id": "clip-beta",
            "position": "bottom-right",
            "size": 0.3,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["position_x"] == 0.35
    assert data["position_y"] == 0.35
    assert data["scale_x"] == 0.3

    # 3. GET /api/v1/compositing/{clip_id}
    resp = await client.get("/api/v1/compositing/clip-alpha")
    assert resp.status_code == 200
    assert resp.json()["blend_mode"] == "overlay"

    # 4. POST /api/v1/compositing/chroma-key
    resp = await client.post(
        "/api/v1/compositing/chroma-key",
        json={
            "clip_id": "clip-alpha",
            "color": "#00FF00",
            "similarity": 0.35,
            "blend": 0.15,
        },
    )
    assert resp.status_code == 200
    ck_data = resp.json()
    assert ck_data["chroma_key"]["color"] == "#00FF00"
    assert ck_data["compositing"]["chroma_key_color"] == "#00FF00"

    # 5. GET /api/v1/compositing/preview-frame/{timeline_id}
    resp = await client.get(f"/api/v1/compositing/preview-frame/{timeline.id}?time_seconds=1.5")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"
    assert len(resp.content) > 100



# ===========================================================================
# Phase 14 Motion Graphics Tests
# ===========================================================================

@pytest.mark.asyncio
async def test_graphics_api_add_text_and_crud(client: AsyncClient, sample_project_and_timeline, db_session: AsyncSession):
    _, timeline = sample_project_and_timeline

    # 1. Add single text layer
    resp = await client.post(
        "/api/v1/graphics/add-text",
        json={
            "timeline_id": str(timeline.id),
            "text": "Welcome to AI Video Director",
            "start_time": 1.0,
            "duration": 4.0,
            "font_size": 52,
            "font_color": "#00FFAA",
            "position_x": 0.5,
            "position_y": 0.2,
            "font_family": "Arial",
        },
    )
    assert resp.status_code == 200
    layer = resp.json()["layer"]
    layer_id = layer["id"]
    assert layer["content"] == "Welcome to AI Video Director"
    assert layer["font_size"] == 52

    # 2. Add lower-third (stacked text layers)
    resp_lt = await client.post(
        "/api/v1/graphics/add-lower-third",
        json={
            "timeline_id": str(timeline.id),
            "name": "Jane Director",
            "title": "Lead Cinematographer",
            "start_time": 2.0,
            "duration": 5.0,
        },
    )
    assert resp_lt.status_code == 200
    layers = resp_lt.json()["layers"]
    assert len(layers) == 2
    assert layers[0]["content"] == "Jane Director"
    assert layers[1]["content"] == "Lead Cinematographer"

    # 3. List layers
    list_resp = await client.get(f"/api/v1/graphics/{timeline.id}")
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 3

    # 4. Update layer
    update_resp = await client.put(
        f"/api/v1/graphics/{layer_id}",
        json={"text": "Updated Title Header", "font_size": 64},
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["layer"]["content"] == "Updated Title Header"
    assert update_resp.json()["layer"]["font_size"] == 64

    # 5. Delete layer
    del_resp = await client.delete(f"/api/v1/graphics/{layer_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_id"] == layer_id

    # Verify list total decreased
    list_resp2 = await client.get(f"/api/v1/graphics/{timeline.id}")
    assert list_resp2.json()["total"] == 2


# ===========================================================================
# Phase 16 Effects System Tests
# ===========================================================================

def test_ffmpeg_effect_filters_mapping():
    compiler = TimelineCompiler()

    # Test blur mapping
    filters = compiler._build_clip_effects({"effects": [{"type": "blur", "intensity": 6}]})
    assert len(filters) == 1
    assert "boxblur=luma_radius=6:luma_power=1" in filters[0]

    # Test sharpen mapping
    filters = compiler._build_clip_effects({"effects": [{"type": "sharpen", "intensity": 2.2}]})
    assert len(filters) == 1
    assert "unsharp=luma_msize_x=5:luma_msize_y=5:luma_amount=2.2" in filters[0]

    # Test vignette mapping
    filters = compiler._build_clip_effects({"effects": [{"type": "vignette", "intensity": 0.7}]})
    assert len(filters) == 1
    assert "vignette=PI/4*0.7" in filters[0]

    # Test film grain mapping
    filters = compiler._build_clip_effects({"effects": [{"type": "film_grain", "intensity": 35}]})
    assert len(filters) == 1
    assert "noise=alls=35:allf=t+u" in filters[0]

    # Test multi-effect stacking
    filters = compiler._build_clip_effects({
        "effects": [
            {"type": "blur", "intensity": 3},
            {"type": "vignette", "intensity": 0.5},
            {"type": "film_grain", "intensity": 20},
        ]
    })
    assert len(filters) == 3


@pytest.mark.asyncio
async def test_effects_api_presets_and_crud(client: AsyncClient, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline

    # 1. GET /api/v1/effects/presets
    preset_resp = await client.get("/api/v1/effects/presets")
    assert preset_resp.status_code == 200
    presets = preset_resp.json()["presets"]
    assert len(presets) >= 6

    # 2. POST /api/v1/effects/apply
    apply_resp = await client.post(
        "/api/v1/effects/apply",
        json={
            "clip_id": "clip-alpha",
            "effect_type": "blur",
            "intensity": 5.0,
            "timeline_id": str(timeline.id),
        },
    )
    assert apply_resp.status_code == 200
    eff = apply_resp.json()["effect"]
    effect_id = eff["id"]
    assert eff["effect_type"] == "blur"
    assert eff["intensity"] == 5.0

    # Apply second effect (vignette)
    await client.post(
        "/api/v1/effects/apply",
        json={
            "clip_id": "clip-alpha",
            "effect_type": "vignette",
            "intensity": 0.65,
            "timeline_id": str(timeline.id),
        },
    )

    # 3. GET /api/v1/effects/clip/{clip_id}
    list_resp = await client.get("/api/v1/effects/clip/clip-alpha")
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 2

    # 4. DELETE /api/v1/effects/{effect_id}
    del_resp = await client.delete(f"/api/v1/effects/{effect_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_id"] == effect_id

    # Verify only 1 effect left
    list_resp2 = await client.get("/api/v1/effects/clip/clip-alpha")
    assert list_resp2.json()["total"] == 1
